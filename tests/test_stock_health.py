"""Spare-parts stock health report: balances, dead stock, risk, value.

Everything is seeded through the CLI; movement and part stamps are
then backdated in the database file (the ledger has no business-date
flag, stamps are entry time) so each scenario sits on known dates.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from tests.conftest import Runner

AS_OF = "2026-06-30"


def ok(run: Runner, text: str, actor: str = "ops.lead") -> dict:  # type: ignore[type-arg]
    status, payload, _ = run(*text.split(), actor=actor)
    assert status == 0, (text, payload)
    return payload  # type: ignore[return-value]


def add_site(run: Runner, code: str = "SITE-01") -> None:
    ok(run, f"site add {code} --name {code} --kind hybrid --grid-limit-kw 100")


def add_part(run: Runner, code: str, reorder: int = 0, unit: str = "each") -> None:
    ok(run, f"part add {code} --name {code}-name --unit {unit} --reorder-point {reorder}")


def receive(run: Runner, code: str, part: str, qty: int, site: str = "SITE-01") -> None:
    ok(run, f"part receive {code} --part {part} --site {site} --quantity {qty}")


def adjust(run: Runner, code: str, part: str, delta: int, site: str = "SITE-01") -> None:
    ok(
        run,
        f"part adjust {code} --part {part} --site {site}"
        f" --quantity-delta {delta} --reason count",
    )


def stamp(db_path: Path, movement: str, on: str) -> None:
    """Backdate one movement to a known day (midday UTC)."""
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "UPDATE stock_movements SET created_at = ? WHERE code = ?",
            (f"{on}T12:00:00Z", movement),
        )


def part_stamp(db_path: Path, part: str, on: str) -> None:
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "UPDATE spare_parts SET created_at = ? WHERE code = ?",
            (f"{on}T12:00:00Z", part),
        )


def health(run: Runner, *extra: str, as_of: str = AS_OF) -> tuple[int, dict]:  # type: ignore[type-arg]
    status, payload, _ = run("part", "stock-health", "--as-of", as_of, *extra)
    assert status in (0, 1), payload
    return status, payload["stock_health"]  # type: ignore[index,return-value]


def line_of(report: dict, part: str, site: str = "SITE-01") -> dict:  # type: ignore[type-arg]
    matches = [row for row in report["lines"] if row["part"] == part and row["site"] == site]
    assert len(matches) == 1, report["lines"]
    return matches[0]


@pytest.fixture()
def stocked(run: Runner, db_path: Path) -> Runner:
    """One site, no parts yet; part stamps default to the real today."""
    add_site(run)
    return run


def test_empty_report_is_healthy_and_zeroed(stocked: Runner) -> None:
    status, report = health(stocked)
    assert status == 0
    assert report["as_of"] == AS_OF
    assert report["site"] is None
    assert report["dead_days"] == 180
    assert report["window_days"] == 90
    assert report["lines"] == []
    assert report["dead_stock"] == []
    assert report["sites"] == []
    assert report["untracked_parts"] == []
    assert report["line_count"] == 0
    assert report["site_count"] == 0
    assert report["part_count"] == 0
    assert report["units_on_hand"] == 0
    assert report["critical_count"] == 0
    assert report["stockout_count"] == 0
    assert report["low_count"] == 0
    assert report["empty_count"] == 0
    assert report["healthy_count"] == 0
    assert report["uncovered_critical_count"] == 0
    assert report["dead_count"] == 0
    assert report["dead_units"] == 0
    assert report["value_cents"] == 0
    assert report["dead_value_cents"] == 0
    assert report["excess_value_cents"] == 0
    assert report["dead_value_bp"] is None
    assert report["unpriced_count"] == 0
    assert report["value_complete"] is True
    assert report["on_order_quantity"] == 0
    assert report["untracked_count"] == 0
    assert report["movements_after_as_of"] == 0
    assert report["health_bp"] is None


def test_filtered_empty_site_still_rolls_up(stocked: Runner) -> None:
    status, report = health(stocked, "--site", "SITE-01")
    assert status == 0
    assert report["site"] == "SITE-01"
    assert report["sites"] == [
        {
            "site": "SITE-01",
            "line_count": 0,
            "units_on_hand": 0,
            "critical_count": 0,
            "stockout_count": 0,
            "low_count": 0,
            "healthy_count": 0,
            "dead_count": 0,
            "dead_units": 0,
            "value_cents": 0,
            "dead_value_cents": 0,
            "excess_value_cents": 0,
            "unpriced_count": 0,
            "on_order_quantity": 0,
            "health_bp": None,
        }
    ]


# (balance, reorder, status, critical, low, deficit, surplus, cover_bp, exit)
STATUS_CASES = [
    (0, 0, "empty", False, True, 0, 0, None, 0),
    (1, 0, "healthy", False, False, 0, 1, None, 0),
    (5, 0, "healthy", False, False, 0, 5, None, 0),
    (0, 1, "stockout", True, True, 1, 0, 0, 1),
    (0, 10, "stockout", True, True, 10, 0, 0, 1),
    (1, 2, "critical", True, True, 1, 0, 5000, 1),
    (1, 3, "critical", True, True, 2, 0, 3333, 1),
    (2, 3, "critical", True, True, 1, 0, 6667, 1),
    (3, 10, "critical", True, True, 7, 0, 3000, 1),
    (9, 10, "critical", True, True, 1, 0, 9000, 1),
    (1, 1, "low", False, True, 0, 0, 10000, 0),
    (10, 10, "low", False, True, 0, 0, 10000, 0),
    (2, 1, "healthy", False, False, 0, 1, 20000, 0),
    (11, 10, "healthy", False, False, 0, 1, 11000, 0),
    (100, 10, "healthy", False, False, 0, 90, 100000, 0),
    (7, 8, "critical", True, True, 1, 0, 8750, 1),
    (5, 6, "critical", True, True, 1, 0, 8333, 1),
    (5, 4, "healthy", False, False, 0, 1, 12500, 0),
]


@pytest.mark.parametrize(
    "balance,reorder,status,critical,low,deficit,surplus,cover_bp,exit_code",
    STATUS_CASES,
)
def test_status_bands_against_reorder_point(
    stocked: Runner,
    db_path: Path,
    balance: int,
    reorder: int,
    status: str,
    critical: bool,
    low: bool,
    deficit: int,
    surplus: int,
    cover_bp: int | None,
    exit_code: int,
) -> None:
    add_part(stocked, "PART-01", reorder=reorder)
    part_stamp(db_path, "PART-01", "2026-01-01")
    # Track the line even at zero balance: receive then adjust away.
    receive(stocked, "MOV-01", "PART-01", max(balance, 1))
    stamp(db_path, "MOV-01", "2026-06-01")
    if balance == 0:
        adjust(stocked, "MOV-02", "PART-01", -1)
        stamp(db_path, "MOV-02", "2026-06-02")
    exit_status, report = health(stocked)
    assert exit_status == exit_code
    line = line_of(report, "PART-01")
    assert line["balance"] == balance
    assert line["reorder_point"] == reorder
    assert line["status"] == status
    assert line["critical"] is critical
    assert line["low"] is low
    assert line["deficit"] == deficit
    assert line["surplus"] == surplus
    assert line["cover_bp"] == cover_bp
    assert report["critical_count"] == (1 if critical else 0)
    assert report["units_on_hand"] == balance
    assert report["line_count"] == 1
    assert report["part_count"] == 1
    assert report["site_count"] == 1


def test_line_identity_fields_pass_through(stocked: Runner, db_path: Path) -> None:
    add_part(stocked, "CABLE-01", reorder=2, unit="metre")
    part_stamp(db_path, "CABLE-01", "2026-01-01")
    receive(stocked, "MOV-01", "CABLE-01", 9)
    stamp(db_path, "MOV-01", "2026-06-15")
    _, report = health(stocked)
    line = line_of(report, "CABLE-01")
    assert line["name"] == "CABLE-01-name"
    assert line["unit"] == "metre"
    assert line["site"] == "SITE-01"
    assert line["movements"] == 1
    assert line["first_movement_on"] == "2026-06-15"
    assert line["last_movement_on"] == "2026-06-15"
    assert line["days_since_movement"] == 15
    assert line["received_quantity"] == 9
    assert line["issued_quantity"] == 0
    assert line["returned_quantity"] == 0
    assert line["adjustment_quantity"] == 0
    assert line["dead"] is False
    assert line["on_order_quantity"] == 0
    assert line["projected_balance"] == 9
    assert line["covered_by_open_order"] is False
    assert line["supplier"] is None
    assert line["lead_time_days"] is None
    assert line["unit_price_cents"] is None
    assert line["value_cents"] is None
    assert line["dead_value_cents"] is None
    assert line["excess_value_cents"] is None
    assert report["unpriced_count"] == 1
    assert report["value_complete"] is False
    assert report["value_cents"] == 0


def test_current_reorder_point_is_used_not_historical(stocked: Runner, db_path: Path) -> None:
    add_part(stocked, "PART-01", reorder=2)
    part_stamp(db_path, "PART-01", "2026-01-01")
    receive(stocked, "MOV-01", "PART-01", 5)
    stamp(db_path, "MOV-01", "2026-06-01")
    _, report = health(stocked)
    assert line_of(report, "PART-01")["status"] == "healthy"
    ok(stocked, "part reorder --part PART-01 --reorder-point 8")
    status, report = health(stocked)
    assert status == 1
    line = line_of(report, "PART-01")
    assert line["status"] == "critical"
    assert line["deficit"] == 3


def _ledger(stocked: Runner, db_path: Path) -> None:
    """PART-01: +10 Jan, -4 Feb (adjust), +6 Aug (after AS_OF)."""
    add_part(stocked, "PART-01", reorder=5)
    part_stamp(db_path, "PART-01", "2026-01-01")
    receive(stocked, "MOV-01", "PART-01", 10)
    stamp(db_path, "MOV-01", "2026-01-10")
    adjust(stocked, "MOV-02", "PART-01", -4)
    stamp(db_path, "MOV-02", "2026-02-10")
    receive(stocked, "MOV-03", "PART-01", 6)
    stamp(db_path, "MOV-03", "2026-08-10")


def test_as_of_rewinds_balance_and_counts_later_movements(stocked: Runner, db_path: Path) -> None:
    _ledger(stocked, db_path)
    status, report = health(stocked)  # AS_OF 2026-06-30, balance 6
    assert status == 0
    line = line_of(report, "PART-01")
    assert line["balance"] == 6
    assert line["movements"] == 2
    assert line["first_movement_on"] == "2026-01-10"
    assert line["last_movement_on"] == "2026-02-10"
    assert line["received_quantity"] == 10
    assert line["adjustment_quantity"] == -4
    assert report["movements_after_as_of"] == 1
    # In January the February adjustment has not happened yet.
    _, report = health(stocked, as_of="2026-01-31")
    line = line_of(report, "PART-01")
    assert line["balance"] == 10
    assert line["movements"] == 1
    assert report["movements_after_as_of"] == 2
    # By September everything is in.
    _, report = health(stocked, as_of="2026-09-01")
    line = line_of(report, "PART-01")
    assert line["balance"] == 12
    assert line["movements"] == 3
    assert report["movements_after_as_of"] == 0


def test_movement_on_as_of_day_is_included_next_day_is_not(stocked: Runner, db_path: Path) -> None:
    add_part(stocked, "PART-01", reorder=5)
    part_stamp(db_path, "PART-01", "2026-01-01")
    receive(stocked, "MOV-01", "PART-01", 3)
    stamp(db_path, "MOV-01", AS_OF)
    receive(stocked, "MOV-02", "PART-01", 4)
    stamp(db_path, "MOV-02", "2026-07-01")
    status, report = health(stocked)
    assert status == 1  # 3 < 5 critical; tomorrow's receipt does not save it
    assert line_of(report, "PART-01")["balance"] == 3
    assert line_of(report, "PART-01")["days_since_movement"] == 0
    assert report["movements_after_as_of"] == 1
    status, report = health(stocked, as_of="2026-07-01")
    assert status == 0
    assert line_of(report, "PART-01")["balance"] == 7


def test_before_any_movement_part_is_untracked_not_zero(stocked: Runner, db_path: Path) -> None:
    _ledger(stocked, db_path)
    status, report = health(stocked, as_of="2026-01-05")
    assert status == 0
    assert report["lines"] == []
    assert report["untracked_count"] == 1
    assert report["untracked_parts"] == [
        {"part": "PART-01", "name": "PART-01-name", "unit": "each", "reorder_point": 5}
    ]
    assert report["movements_after_as_of"] == 3


def test_part_created_after_as_of_is_not_untracked(stocked: Runner, db_path: Path) -> None:
    add_part(stocked, "LATE-01", reorder=1)
    part_stamp(db_path, "LATE-01", "2026-07-15")
    _, report = health(stocked)
    assert report["untracked_parts"] == []
    _, report = health(stocked, as_of="2026-07-15")
    assert [row["part"] for row in report["untracked_parts"]] == ["LATE-01"]


def test_untracked_scoped_by_site_filter(stocked: Runner, db_path: Path) -> None:
    add_site(stocked, "SITE-02")
    add_part(stocked, "PART-01", reorder=1)
    part_stamp(db_path, "PART-01", "2026-01-01")
    add_part(stocked, "PART-02", reorder=1)
    part_stamp(db_path, "PART-02", "2026-01-01")
    receive(stocked, "MOV-01", "PART-01", 5, site="SITE-01")
    stamp(db_path, "MOV-01", "2026-06-01")
    # Fleet-wide only PART-02 is untracked.
    _, report = health(stocked)
    assert [row["part"] for row in report["untracked_parts"]] == ["PART-02"]
    # At SITE-02 neither part is tracked there.
    _, report = health(stocked, "--site", "SITE-02")
    assert [row["part"] for row in report["untracked_parts"]] == ["PART-01", "PART-02"]
    assert report["lines"] == []
    # At SITE-01 only PART-02 is missing.
    _, report = health(stocked, "--site", "SITE-01")
    assert [row["part"] for row in report["untracked_parts"]] == ["PART-02"]


# (last movement, days since AS_OF, dead at default 180)
DEAD_CASES = [
    ("2026-06-30", 0, False),
    ("2026-06-29", 1, False),
    ("2026-01-02", 179, False),
    ("2026-01-01", 180, True),
    ("2025-12-31", 181, True),
    ("2025-06-30", 365, True),
    ("2020-01-01", 2372, True),
]


@pytest.mark.parametrize("last_on,days_since,dead", DEAD_CASES)
def test_dead_stock_age_boundary(
    stocked: Runner, db_path: Path, last_on: str, days_since: int, dead: bool
) -> None:
    add_part(stocked, "PART-01", reorder=1)
    part_stamp(db_path, "PART-01", "2019-01-01")
    receive(stocked, "MOV-01", "PART-01", 4)
    stamp(db_path, "MOV-01", last_on)
    status, report = health(stocked)
    assert status == 0  # dead alone never fails the report
    line = line_of(report, "PART-01")
    assert line["days_since_movement"] == days_since
    assert line["dead"] is dead
    assert report["dead_count"] == (1 if dead else 0)
    assert report["dead_units"] == (4 if dead else 0)
    assert [row["part"] for row in report["dead_stock"]] == (["PART-01"] if dead else [])


def test_zero_balance_is_never_dead(stocked: Runner, db_path: Path) -> None:
    add_part(stocked, "PART-01", reorder=0)
    part_stamp(db_path, "PART-01", "2020-01-01")
    receive(stocked, "MOV-01", "PART-01", 2)
    stamp(db_path, "MOV-01", "2020-02-01")
    adjust(stocked, "MOV-02", "PART-01", -2)
    stamp(db_path, "MOV-02", "2020-03-01")
    _, report = health(stocked)
    line = line_of(report, "PART-01")
    assert line["status"] == "empty"
    assert line["dead"] is False
    assert report["dead_count"] == 0


def test_custom_dead_days(stocked: Runner, db_path: Path) -> None:
    add_part(stocked, "PART-01", reorder=1)
    part_stamp(db_path, "PART-01", "2026-01-01")
    receive(stocked, "MOV-01", "PART-01", 4)
    stamp(db_path, "MOV-01", "2026-05-31")  # 30 days before AS_OF
    _, report = health(stocked, "--dead-days", "30")
    assert line_of(report, "PART-01")["dead"] is True
    assert report["dead_days"] == 30
    _, report = health(stocked, "--dead-days", "31")
    assert line_of(report, "PART-01")["dead"] is False
    _, report = health(stocked, "--dead-days", "1")
    assert line_of(report, "PART-01")["dead"] is True


def test_recent_movement_revives_dead_line(stocked: Runner, db_path: Path) -> None:
    add_part(stocked, "PART-01", reorder=1)
    part_stamp(db_path, "PART-01", "2020-01-01")
    receive(stocked, "MOV-01", "PART-01", 10)
    stamp(db_path, "MOV-01", "2020-02-01")
    _, report = health(stocked)
    assert line_of(report, "PART-01")["dead"] is True
    adjust(stocked, "MOV-02", "PART-01", -1)
    stamp(db_path, "MOV-02", "2026-06-29")
    _, report = health(stocked)
    line = line_of(report, "PART-01")
    assert line["dead"] is False
    assert line["balance"] == 9
    assert line["first_movement_on"] == "2020-02-01"
    assert line["adjustment_quantity"] == -1


def stamp_kind(db_path: Path, kind: str, on: str, *, skip: int = 0) -> None:
    """Backdate the (skip+1)-th movement of a kind, in ledger order."""
    with sqlite3.connect(db_path) as conn:
        rows = conn.execute(
            "SELECT code FROM stock_movements WHERE kind = ? ORDER BY id", (kind,)
        ).fetchall()
        conn.execute(
            "UPDATE stock_movements SET created_at = ? WHERE code = ?",
            (f"{on}T12:00:00Z", rows[skip][0]),
        )


@pytest.fixture()
def workshop(seeded: Runner) -> Runner:
    """Seeded site/asset plus an open work order for consumption."""
    ok(seeded, "work add WO-01 --asset PV-01 --title Replace-parts")
    return seeded


def consume(run: Runner, part: str, qty: int) -> None:
    ok(run, f"part consume --work-order WO-01 --part {part} --quantity {qty}")


def test_demand_window_boundaries_and_cover(workshop: Runner, db_path: Path) -> None:
    add_part(workshop, "PART-01", reorder=2)
    part_stamp(db_path, "PART-01", "2026-01-01")
    receive(workshop, "MOV-01", "PART-01", 100)
    stamp(db_path, "MOV-01", "2026-01-05")
    consume(workshop, "PART-01", 10)  # on window start: excluded
    stamp_kind(db_path, "issue", "2026-04-01")
    consume(workshop, "PART-01", 9)  # first day inside the window
    stamp_kind(db_path, "issue", "2026-04-02", skip=1)
    consume(workshop, "PART-01", 1)  # on as_of itself: included
    stamp_kind(db_path, "issue", AS_OF, skip=2)
    _, report = health(workshop)
    line = line_of(report, "PART-01")
    assert line["balance"] == 80
    assert line["issued_quantity"] == 20
    assert line["issued_in_window"] == 10
    assert line["returned_in_window"] == 0
    assert line["net_demand_in_window"] == 10
    # 80 units at 10 per 90 days = 720 days of cover.
    assert line["cover_milli_days"] == 720_000
    assert line["stockout_risk"] == "low"
    assert line["status"] == "healthy"


def test_returns_net_against_demand(workshop: Runner, db_path: Path) -> None:
    add_part(workshop, "PART-01", reorder=2)
    part_stamp(db_path, "PART-01", "2026-01-01")
    receive(workshop, "MOV-01", "PART-01", 50)
    stamp(db_path, "MOV-01", "2026-05-01")
    consume(workshop, "PART-01", 20)
    stamp_kind(db_path, "issue", "2026-05-10")
    ok(workshop, "part return MOV-02 --work-order WO-01 --part PART-01 --quantity 5")
    stamp(db_path, "MOV-02", "2026-05-12")
    _, report = health(workshop)
    line = line_of(report, "PART-01")
    assert line["balance"] == 35
    assert line["issued_quantity"] == 20
    assert line["returned_quantity"] == 5
    assert line["issued_in_window"] == 20
    assert line["returned_in_window"] == 5
    assert line["net_demand_in_window"] == 15
    assert line["cover_milli_days"] == 35 * 90 * 1000 // 15
    assert line["movements"] == 3


def test_returns_above_issues_floor_demand_at_zero(workshop: Runner, db_path: Path) -> None:
    add_part(workshop, "PART-01", reorder=2)
    part_stamp(db_path, "PART-01", "2026-01-01")
    receive(workshop, "MOV-01", "PART-01", 50)
    stamp(db_path, "MOV-01", "2026-01-05")
    consume(workshop, "PART-01", 10)  # before the window
    stamp_kind(db_path, "issue", "2026-02-01")
    ok(workshop, "part return MOV-02 --work-order WO-01 --part PART-01 --quantity 10")
    stamp(db_path, "MOV-02", "2026-06-01")  # return inside, issue outside
    _, report = health(workshop)
    line = line_of(report, "PART-01")
    assert line["issued_in_window"] == 0
    assert line["returned_in_window"] == 10
    assert line["net_demand_in_window"] == 0
    assert line["cover_milli_days"] is None
    assert line["stockout_risk"] == "low"


def test_no_demand_means_no_cover_figure(stocked: Runner, db_path: Path) -> None:
    add_part(stocked, "PART-01", reorder=2)
    part_stamp(db_path, "PART-01", "2026-01-01")
    receive(stocked, "MOV-01", "PART-01", 3)
    stamp(db_path, "MOV-01", "2026-06-01")
    _, report = health(stocked)
    line = line_of(report, "PART-01")
    assert line["net_demand_in_window"] == 0
    assert line["cover_milli_days"] is None
    assert line["stockout_risk"] == "low"  # healthy, no demand signal


def test_adjustments_and_receipts_are_not_demand(stocked: Runner, db_path: Path) -> None:
    add_part(stocked, "PART-01", reorder=2)
    part_stamp(db_path, "PART-01", "2026-01-01")
    receive(stocked, "MOV-01", "PART-01", 50)
    stamp(db_path, "MOV-01", "2026-06-01")
    adjust(stocked, "MOV-02", "PART-01", -40)
    stamp(db_path, "MOV-02", "2026-06-10")
    _, report = health(stocked)
    line = line_of(report, "PART-01")
    assert line["balance"] == 10
    assert line["adjustment_quantity"] == -40
    assert line["net_demand_in_window"] == 0
    assert line["cover_milli_days"] is None


def test_custom_window_days(workshop: Runner, db_path: Path) -> None:
    add_part(workshop, "PART-01", reorder=1)
    part_stamp(db_path, "PART-01", "2026-01-01")
    receive(workshop, "MOV-01", "PART-01", 100)
    stamp(db_path, "MOV-01", "2026-01-05")
    consume(workshop, "PART-01", 30)
    stamp_kind(db_path, "issue", "2026-05-31")  # 30 days before AS_OF
    _, report = health(workshop, "--window-days", "30")
    line = line_of(report, "PART-01")
    assert report["window_days"] == 30
    assert line["issued_in_window"] == 0  # window start is exclusive
    _, report = health(workshop, "--window-days", "31")
    line = line_of(report, "PART-01")
    assert line["issued_in_window"] == 30
    assert line["cover_milli_days"] == 70 * 31 * 1000 // 30


# (balance after issue, issued in 90d window, cover milli-days, risk)
# Reorder point 1 keeps every line healthy, isolating the cover rule;
# no catalogue, so the assumed lead is 14 days.
RISK_CASES = [
    (100, 10, 900_000, "low"),
    (45, 90, 45_000, "medium"),  # exactly 45 days of cover
    (46, 90, 46_000, "low"),
    (44, 90, 44_000, "medium"),
    (15, 90, 15_000, "medium"),  # above the 14-day lead, within 45
    (14, 90, 14_000, "high"),  # cover exactly the lead time
    (13, 90, 13_000, "high"),
    (1, 90, 1_000, "high"),
    (2, 3, 60_000, "low"),
    (1, 2, 45_000, "medium"),
    (3, 20, 13_500, "high"),
    (7, 20, 31_500, "medium"),
]


@pytest.mark.parametrize("balance,issued,cover,risk", RISK_CASES)
def test_stockout_risk_from_cover(
    workshop: Runner, db_path: Path, balance: int, issued: int, cover: int, risk: str
) -> None:
    add_part(workshop, "PART-01", reorder=1)
    part_stamp(db_path, "PART-01", "2026-01-01")
    receive(workshop, "MOV-01", "PART-01", balance + issued)
    stamp(db_path, "MOV-01", "2026-05-01")
    consume(workshop, "PART-01", issued)
    stamp_kind(db_path, "issue", "2026-06-01")
    status, report = health(workshop)
    assert status == 0
    line = line_of(report, "PART-01")
    assert line["status"] in ("healthy", "low")
    assert line["cover_milli_days"] == cover
    assert line["stockout_risk"] == risk


def test_risk_bands_for_low_critical_stockout_empty(stocked: Runner, db_path: Path) -> None:
    for code, reorder, qty in [
        ("LOW-01", 5, 5),
        ("CRIT-01", 5, 3),
        ("OUT-01", 5, 0),
        ("EMPTY-01", 0, 0),
    ]:
        add_part(stocked, code, reorder=reorder)
        part_stamp(db_path, code, "2026-01-01")
        receive(stocked, f"MOV-{code}", code, max(qty, 1))
        stamp(db_path, f"MOV-{code}", "2026-06-01")
        if qty == 0:
            adjust(stocked, f"ADJ-{code}", code, -1)
            stamp(db_path, f"ADJ-{code}", "2026-06-02")
    status, report = health(stocked)
    assert status == 1
    assert line_of(report, "LOW-01")["stockout_risk"] == "medium"
    assert line_of(report, "CRIT-01")["stockout_risk"] == "high"
    assert line_of(report, "OUT-01")["stockout_risk"] == "stockout"
    assert line_of(report, "EMPTY-01")["stockout_risk"] == "low"
    assert report["critical_count"] == 2
    assert report["stockout_count"] == 1
    assert report["low_count"] == 1
    assert report["empty_count"] == 1
    assert report["healthy_count"] == 0
    assert report["health_bp"] == 0


def add_supplier(run: Runner, code: str, lead: int) -> None:
    ok(run, f"supplier add {code} --name {code} --kind distributor --lead-time-days {lead}")


def catalog(run: Runner, supplier: str, part: str, price: str, lead: int | None = None) -> None:
    text = f"supplier catalog-add {supplier} --part {part} --unit-price-usd {price}"
    if lead is not None:
        text += f" --lead-time-days {lead}"
    ok(run, text)


def test_value_tied_up_at_cheapest_catalogue_price(stocked: Runner, db_path: Path) -> None:
    add_part(stocked, "PART-01", reorder=4)
    part_stamp(db_path, "PART-01", "2026-01-01")
    add_supplier(stocked, "SUP-01", lead=14)
    add_supplier(stocked, "SUP-02", lead=30)
    catalog(stocked, "SUP-01", "PART-01", "12.50", lead=5)
    catalog(stocked, "SUP-02", "PART-01", "9.00")  # cheaper wins, slower lead
    receive(stocked, "MOV-01", "PART-01", 10)
    stamp(db_path, "MOV-01", "2026-06-01")
    _, report = health(stocked)
    line = line_of(report, "PART-01")
    assert line["supplier"] == "SUP-02"
    assert line["unit_price_cents"] == 900
    assert line["lead_time_days"] == 30
    assert line["value_cents"] == 9000
    assert line["excess_value_cents"] == 6 * 900  # surplus over reorder 4
    assert line["dead_value_cents"] == 0
    assert report["value_cents"] == 9000
    assert report["excess_value_cents"] == 5400
    assert report["value_complete"] is True
    assert report["unpriced_count"] == 0


def test_catalogue_tie_breaks_on_lead_then_supplier_code(stocked: Runner, db_path: Path) -> None:
    add_part(stocked, "PART-01", reorder=1)
    part_stamp(db_path, "PART-01", "2026-01-01")
    add_supplier(stocked, "SUP-02", lead=20)
    add_supplier(stocked, "SUP-01", lead=20)
    add_supplier(stocked, "SUP-03", lead=7)
    catalog(stocked, "SUP-02", "PART-01", "5.00")
    catalog(stocked, "SUP-01", "PART-01", "5.00")
    catalog(stocked, "SUP-03", "PART-01", "5.00", lead=9)
    receive(stocked, "MOV-01", "PART-01", 2)
    stamp(db_path, "MOV-01", "2026-06-01")
    _, report = health(stocked)
    line = line_of(report, "PART-01")
    assert line["supplier"] == "SUP-03"  # same price, fastest effective lead
    assert line["lead_time_days"] == 9
    # Drop SUP-03's lead advantage by repricing it dearer.
    catalog(stocked, "SUP-03", "PART-01", "6.00", lead=9)
    _, report = health(stocked)
    line = line_of(report, "PART-01")
    assert line["supplier"] == "SUP-01"  # same price and lead: code order
    assert line["lead_time_days"] == 20


def test_suspended_supplier_price_is_ignored(stocked: Runner, db_path: Path) -> None:
    add_part(stocked, "PART-01", reorder=1)
    part_stamp(db_path, "PART-01", "2026-01-01")
    add_supplier(stocked, "SUP-01", lead=5)
    add_supplier(stocked, "SUP-02", lead=5)
    catalog(stocked, "SUP-01", "PART-01", "1.00")
    catalog(stocked, "SUP-02", "PART-01", "8.00")
    ok(stocked, "supplier status SUP-01 suspended")
    receive(stocked, "MOV-01", "PART-01", 3)
    stamp(db_path, "MOV-01", "2026-06-01")
    _, report = health(stocked)
    line = line_of(report, "PART-01")
    assert line["supplier"] == "SUP-02"
    assert line["value_cents"] == 2400
    ok(stocked, "supplier status SUP-02 terminated")
    _, report = health(stocked)
    line = line_of(report, "PART-01")
    assert line["supplier"] is None
    assert line["value_cents"] is None
    assert report["value_complete"] is False


def test_dead_and_excess_value_and_dead_share(stocked: Runner, db_path: Path) -> None:
    add_supplier(stocked, "SUP-01", lead=5)
    for code, reorder, qty, price, on in [
        ("DEAD-01", 2, 10, "10.00", "2025-01-01"),
        ("LIVE-01", 2, 10, "10.00", "2026-06-01"),
        ("DEAD-02", 0, 5, "2.00", "2025-06-01"),
    ]:
        add_part(stocked, code, reorder=reorder)
        part_stamp(db_path, code, "2024-01-01")
        catalog(stocked, "SUP-01", code, price)
        receive(stocked, f"MOV-{code}", code, qty)
        stamp(db_path, f"MOV-{code}", on)
    _, report = health(stocked)
    assert report["value_cents"] == 10000 + 10000 + 1000
    assert report["dead_value_cents"] == 10000 + 1000
    assert report["dead_value_bp"] == 5238  # 11000/21000 half-up
    assert report["excess_value_cents"] == 8000 + 8000 + 1000
    assert report["dead_count"] == 2
    assert report["dead_units"] == 15
    # Dead lines repeat worst-value first.
    assert [row["part"] for row in report["dead_stock"]] == ["DEAD-01", "DEAD-02"]
    assert line_of(report, "LIVE-01")["dead_value_cents"] == 0
    assert line_of(report, "DEAD-01")["excess_value_cents"] == 8000


def test_unpriced_lines_do_not_value_at_zero(stocked: Runner, db_path: Path) -> None:
    add_supplier(stocked, "SUP-01", lead=5)
    add_part(stocked, "PRICED-01", reorder=1)
    part_stamp(db_path, "PRICED-01", "2026-01-01")
    catalog(stocked, "SUP-01", "PRICED-01", "3.00")
    receive(stocked, "MOV-01", "PRICED-01", 10)
    stamp(db_path, "MOV-01", "2026-06-01")
    add_part(stocked, "ORPHAN-01", reorder=1)
    part_stamp(db_path, "ORPHAN-01", "2026-01-01")
    receive(stocked, "MOV-02", "ORPHAN-01", 10)
    stamp(db_path, "MOV-02", "2025-01-01")  # dead and unpriced
    _, report = health(stocked)
    assert report["value_cents"] == 3000
    assert report["dead_value_cents"] == 0
    assert report["dead_count"] == 1
    assert report["unpriced_count"] == 1
    assert report["value_complete"] is False
    orphan = line_of(report, "ORPHAN-01")
    assert orphan["dead"] is True
    assert orphan["dead_value_cents"] is None
    assert orphan["excess_value_cents"] is None


def test_zero_price_catalogue_values_at_zero_but_complete(stocked: Runner, db_path: Path) -> None:
    add_supplier(stocked, "SUP-01", lead=5)
    add_part(stocked, "PART-01", reorder=1)
    part_stamp(db_path, "PART-01", "2026-01-01")
    catalog(stocked, "SUP-01", "PART-01", "0")
    receive(stocked, "MOV-01", "PART-01", 10)
    stamp(db_path, "MOV-01", "2026-06-01")
    _, report = health(stocked)
    line = line_of(report, "PART-01")
    assert line["unit_price_cents"] == 0
    assert line["value_cents"] == 0
    assert report["value_complete"] is True
    assert report["dead_value_bp"] is None  # no value to share out


def test_lead_time_drives_high_risk_threshold(workshop: Runner, db_path: Path) -> None:
    add_supplier(workshop, "SUP-01", lead=60)
    add_part(workshop, "PART-01", reorder=1)
    part_stamp(db_path, "PART-01", "2026-01-01")
    catalog(workshop, "SUP-01", "PART-01", "5.00")  # 60-day lead
    receive(workshop, "MOV-01", "PART-01", 140)
    stamp(db_path, "MOV-01", "2026-05-01")
    consume(workshop, "PART-01", 90)
    stamp_kind(db_path, "issue", "2026-06-01")
    _, report = health(workshop)
    line = line_of(report, "PART-01")
    assert line["balance"] == 50
    assert line["cover_milli_days"] == 50_000  # within the 60-day lead
    assert line["stockout_risk"] == "high"
    assert line["status"] == "healthy"


def place_order(
    run: Runner,
    code: str,
    part: str,
    qty: int,
    *,
    ordered: str = "2026-06-01",
    site: str = "SITE-01",
) -> None:
    ok(run, f"purchase add {code} --supplier SUP-01 --site {site} --ordered-on {ordered}")
    ok(run, f"purchase line-add {code} --part {part} --quantity {qty}")
    ok(run, f"purchase approve {code}", actor="finance.lead")
    ok(run, f"purchase place {code}")


@pytest.fixture()
def ordering(stocked: Runner, db_path: Path) -> Runner:
    """PART-01 critical at 3 of reorder 10, catalogued by SUP-01."""
    add_supplier(stocked, "SUP-01", lead=5)
    add_part(stocked, "PART-01", reorder=10)
    part_stamp(db_path, "PART-01", "2026-01-01")
    catalog(stocked, "SUP-01", "PART-01", "4.00")
    receive(stocked, "MOV-01", "PART-01", 3)
    stamp(db_path, "MOV-01", "2026-06-01")
    return stocked


def test_open_order_projects_balance_and_covers_critical(ordering: Runner) -> None:
    place_order(ordering, "PO-01", "PART-01", 7)
    status, report = health(ordering)
    assert status == 1  # physical balance is still critical
    line = line_of(report, "PART-01")
    assert line["on_order_quantity"] == 7
    assert line["projected_balance"] == 10
    assert line["covered_by_open_order"] is True
    assert report["on_order_quantity"] == 7
    assert report["critical_count"] == 1
    assert report["uncovered_critical_count"] == 0


def test_open_order_short_of_reorder_does_not_cover(ordering: Runner) -> None:
    place_order(ordering, "PO-01", "PART-01", 6)
    _, report = health(ordering)
    line = line_of(report, "PART-01")
    assert line["projected_balance"] == 9
    assert line["covered_by_open_order"] is False
    assert report["uncovered_critical_count"] == 1


def test_draft_and_cancelled_orders_do_not_count(ordering: Runner) -> None:
    ok(ordering, "purchase add PO-01 --supplier SUP-01 --site SITE-01 --ordered-on 2026-06-01")
    ok(ordering, "purchase line-add PO-01 --part PART-01 --quantity 20")
    _, report = health(ordering)
    assert line_of(report, "PART-01")["on_order_quantity"] == 0  # draft
    ok(ordering, "purchase approve PO-01", actor="finance.lead")
    _, report = health(ordering)
    assert line_of(report, "PART-01")["on_order_quantity"] == 0  # approved, unplaced
    ok(ordering, "purchase place PO-01")
    _, report = health(ordering)
    assert line_of(report, "PART-01")["on_order_quantity"] == 20
    ok(ordering, "purchase cancel PO-01")
    _, report = health(ordering)
    assert line_of(report, "PART-01")["on_order_quantity"] == 0


def test_order_placed_after_as_of_does_not_count(ordering: Runner) -> None:
    place_order(ordering, "PO-01", "PART-01", 20, ordered="2026-07-01")
    _, report = health(ordering)
    assert line_of(report, "PART-01")["on_order_quantity"] == 0
    _, report = health(ordering, as_of="2026-07-01")
    assert line_of(report, "PART-01")["on_order_quantity"] == 20


def test_partially_received_order_counts_outstanding_only(ordering: Runner, db_path: Path) -> None:
    place_order(ordering, "PO-01", "PART-01", 20)
    ok(
        ordering,
        "receipt record GR-01 --purchase PO-01 --received-on 2026-06-10 --lines PART-01:8",
    )
    # The receipt posts a stock movement stamped today; backdate it.
    stamp_kind(db_path, "receipt", "2026-06-10", skip=1)
    _, report = health(ordering)
    line = line_of(report, "PART-01")
    assert line["balance"] == 11
    assert line["on_order_quantity"] == 12
    assert line["projected_balance"] == 23
    assert line["status"] == "healthy"
    assert line["covered_by_open_order"] is False  # not critical to begin with


def test_fully_received_order_counts_nothing(ordering: Runner, db_path: Path) -> None:
    place_order(ordering, "PO-01", "PART-01", 7)
    ok(
        ordering,
        "receipt record GR-01 --purchase PO-01 --received-on 2026-06-10 --lines PART-01:7",
    )
    stamp_kind(db_path, "receipt", "2026-06-10", skip=1)
    status, report = health(ordering)
    assert status == 0
    line = line_of(report, "PART-01")
    assert line["balance"] == 10
    assert line["status"] == "low"
    assert line["on_order_quantity"] == 0


def test_on_order_is_scoped_to_the_order_site(ordering: Runner, db_path: Path) -> None:
    add_site(ordering, "SITE-02")
    receive(ordering, "MOV-02", "PART-01", 3, site="SITE-02")
    stamp(db_path, "MOV-02", "2026-06-01")
    place_order(ordering, "PO-01", "PART-01", 20, site="SITE-02")
    _, report = health(ordering)
    assert line_of(report, "PART-01", "SITE-01")["on_order_quantity"] == 0
    assert line_of(report, "PART-01", "SITE-01")["covered_by_open_order"] is False
    assert line_of(report, "PART-01", "SITE-02")["on_order_quantity"] == 20
    assert line_of(report, "PART-01", "SITE-02")["covered_by_open_order"] is True
    assert report["critical_count"] == 2
    assert report["uncovered_critical_count"] == 1
    assert report["on_order_quantity"] == 20


def test_multiple_open_orders_accumulate(ordering: Runner) -> None:
    place_order(ordering, "PO-01", "PART-01", 4)
    place_order(ordering, "PO-02", "PART-01", 5, ordered="2026-06-15")
    _, report = health(ordering)
    line = line_of(report, "PART-01")
    assert line["on_order_quantity"] == 9
    assert line["projected_balance"] == 12
    assert line["covered_by_open_order"] is True


@pytest.fixture()
def fleet(stocked: Runner, db_path: Path) -> Runner:
    """Three sites with a mix of healthy, low, critical and dead lines."""
    add_site(stocked, "SITE-02")
    add_site(stocked, "SITE-03")
    add_supplier(stocked, "SUP-01", lead=5)
    rows = [
        # part, site, reorder, qty, price, movement day
        ("FUSE-01", "SITE-01", 10, 20, "1.00", "2026-06-01"),
        ("FUSE-01", "SITE-02", 10, 4, "1.00", "2026-06-01"),
        ("CABLE-01", "SITE-01", 5, 5, "2.00", "2026-06-01"),
        ("CABLE-01", "SITE-03", 5, 0, "2.00", "2026-06-01"),
        ("MOTOR-01", "SITE-02", 1, 3, None, "2025-01-01"),
        ("MOTOR-01", "SITE-03", 1, 8, None, "2026-06-01"),
    ]
    seen: set[str] = set()
    for index, (part, site, reorder, qty, price, on) in enumerate(rows):
        if part not in seen:
            add_part(stocked, part, reorder=reorder)
            part_stamp(db_path, part, "2024-01-01")
            if price is not None:
                catalog(stocked, "SUP-01", part, price)
            seen.add(part)
        receive(stocked, f"MOV-{index:02d}", part, max(qty, 1), site=site)
        stamp(db_path, f"MOV-{index:02d}", on)
        if qty == 0:
            adjust(stocked, f"ADJ-{index:02d}", part, -1, site=site)
            stamp(db_path, f"ADJ-{index:02d}", on)
    return stocked


def test_per_site_rollup_and_fleet_totals(fleet: Runner) -> None:
    status, report = health(fleet)
    assert status == 1
    assert report["line_count"] == 6
    assert report["site_count"] == 3
    assert report["part_count"] == 3
    assert report["units_on_hand"] == 20 + 4 + 5 + 0 + 3 + 8
    assert report["critical_count"] == 2  # FUSE@02, CABLE@03 stockout
    assert report["stockout_count"] == 1
    assert report["low_count"] == 1
    assert report["healthy_count"] == 3
    assert report["health_bp"] == 5000
    assert report["dead_count"] == 1
    assert report["dead_units"] == 3
    assert report["value_cents"] == 2000 + 400 + 1000 + 0
    assert report["unpriced_count"] == 2
    assert report["value_complete"] is False
    sites = {row["site"]: row for row in report["sites"]}
    assert [row["site"] for row in report["sites"]] == ["SITE-01", "SITE-02", "SITE-03"]
    one = sites["SITE-01"]
    assert one["line_count"] == 2
    assert one["units_on_hand"] == 25
    assert one["critical_count"] == 0
    assert one["low_count"] == 1
    assert one["healthy_count"] == 1
    assert one["health_bp"] == 5000
    assert one["value_cents"] == 3000
    assert one["excess_value_cents"] == 1000
    two = sites["SITE-02"]
    assert two["line_count"] == 2
    assert two["units_on_hand"] == 7
    assert two["critical_count"] == 1
    assert two["dead_count"] == 1
    assert two["dead_units"] == 3
    assert two["value_cents"] == 400
    assert two["unpriced_count"] == 1
    three = sites["SITE-03"]
    assert three["stockout_count"] == 1
    assert three["critical_count"] == 1
    assert three["healthy_count"] == 1
    assert three["value_cents"] == 0
    # Rollups reconcile with the fleet totals.
    for key in ("line_count", "units_on_hand", "critical_count", "value_cents"):
        assert sum(row[key] for row in report["sites"]) == report[key]


def test_site_filter_scopes_lines_rollup_and_exit(fleet: Runner) -> None:
    status, report = health(fleet, "--site", "SITE-01")
    assert status == 0  # critical lines live at other sites
    assert report["line_count"] == 2
    assert report["site_count"] == 1
    assert [row["site"] for row in report["sites"]] == ["SITE-01"]
    assert {row["site"] for row in report["lines"]} == {"SITE-01"}
    status, report = health(fleet, "--site", "SITE-03")
    assert status == 1
    assert report["stockout_count"] == 1
    assert report["untracked_count"] == 1  # FUSE-01 not stocked at SITE-03
    assert report["untracked_parts"][0]["part"] == "FUSE-01"


def test_lines_sort_worst_first_then_deficit(fleet: Runner) -> None:
    _, report = health(fleet)
    order = [(row["status"], row["part"], row["site"]) for row in report["lines"]]
    assert order == [
        ("stockout", "CABLE-01", "SITE-03"),
        ("critical", "FUSE-01", "SITE-02"),
        ("low", "CABLE-01", "SITE-01"),
        ("healthy", "FUSE-01", "SITE-01"),
        ("healthy", "MOTOR-01", "SITE-02"),
        ("healthy", "MOTOR-01", "SITE-03"),
    ]


def test_sort_ties_break_by_site_then_part(stocked: Runner, db_path: Path) -> None:
    add_site(stocked, "SITE-02")
    for part in ("PART-B", "PART-A"):
        add_part(stocked, part, reorder=10)
        part_stamp(db_path, part, "2026-01-01")
        for site in ("SITE-02", "SITE-01"):
            receive(stocked, f"MOV-{part}-{site}", part, 5, site=site)
            stamp(db_path, f"MOV-{part}-{site}", "2026-06-01")
    _, report = health(stocked)
    order = [(row["site"], row["part"]) for row in report["lines"]]
    assert order == [
        ("SITE-01", "PART-A"),
        ("SITE-01", "PART-B"),
        ("SITE-02", "PART-A"),
        ("SITE-02", "PART-B"),
    ]
    assert all(row["deficit"] == 5 for row in report["lines"])


ERROR_CASES = [
    (("part", "stock-health", "--as-of", "not-a-date"), 2, "bad_date"),
    (("part", "stock-health", "--as-of", "2026-13-01"), 2, "bad_date"),
    (("part", "stock-health", "--as-of", AS_OF, "--dead-days", "0"), 2, "days_out_of_range"),
    (("part", "stock-health", "--as-of", AS_OF, "--dead-days", "-1"), 2, "negative_value"),
    (
        ("part", "stock-health", "--as-of", AS_OF, "--dead-days", "3651"),
        2,
        "days_out_of_range",
    ),
    (
        ("part", "stock-health", "--as-of", AS_OF, "--window-days", "0"),
        2,
        "days_out_of_range",
    ),
    (
        ("part", "stock-health", "--as-of", AS_OF, "--window-days", "-30"),
        2,
        "negative_value",
    ),
    (
        ("part", "stock-health", "--as-of", AS_OF, "--window-days", "3651"),
        2,
        "days_out_of_range",
    ),
    (("part", "stock-health", "--as-of", AS_OF, "--site", "SITE-99"), 1, "site_not_found"),
    (("part", "stock-health", "--as-of", AS_OF, "--site", "bad site"), 2, "bad_code"),
]


@pytest.mark.parametrize("argv,status,error", ERROR_CASES)
def test_validation_errors(stocked: Runner, argv: tuple[str, ...], status: int, error: str) -> None:
    got_status, payload, _ = stocked(*argv)
    assert got_status == status
    assert payload["error"] == error  # type: ignore[index]


def test_boundary_day_counts_are_accepted(stocked: Runner) -> None:
    for extra in (
        ("--dead-days", "1"),
        ("--dead-days", "3650"),
        ("--window-days", "1"),
        ("--window-days", "3650"),
    ):
        status, report = health(stocked, *extra)
        assert status == 0
        assert report["dead_days"] == int(extra[1]) if extra[0] == "--dead-days" else True


def test_text_output_headlines_and_exit(fleet: Runner) -> None:
    status, _, text = fleet("part", "stock-health", "--as-of", AS_OF, as_json=False)
    assert status == 1
    assert f"stock_health as of {AS_OF}" in text
    assert "critical_count: 2" in text
    assert "stockout_count: 1" in text
    assert "dead_count: 1" in text
    assert "value_cents: 3400" in text
    status, _, text = fleet(
        "part", "stock-health", "--as-of", AS_OF, "--site", "SITE-01", as_json=False
    )
    assert status == 0
    assert "critical_count: 0" in text


def test_report_is_read_only(fleet: Runner) -> None:
    before = ok(fleet, "part stock")["stock"]
    movements_before = ok(fleet, "part movements")["count"]
    health(fleet)
    health(fleet, "--site", "SITE-02", "--dead-days", "1")
    assert ok(fleet, "part stock")["stock"] == before
    assert ok(fleet, "part movements")["count"] == movements_before


def _expected_status(balance: int, reorder: int) -> str:
    if balance == 0:
        return "stockout" if reorder > 0 else "empty"
    if balance < reorder:
        return "critical"
    return "low" if balance == reorder else "healthy"


def test_generated_fleet_matches_independent_model(stocked: Runner, db_path: Path) -> None:
    """A 4-site x 8-part grid seeded by formula, checked against a model."""
    from datetime import date, timedelta

    sites = ["SITE-01", "SITE-02", "SITE-03", "SITE-04"]
    for site in sites[1:]:
        add_site(stocked, site)
    add_supplier(stocked, "SUP-01", lead=5)
    as_of = date(2026, 6, 30)
    model: list[dict] = []  # type: ignore[type-arg]
    for p in range(8):
        part = f"PART-{p:02d}"
        reorder = (p * 3) % 7
        add_part(stocked, part, reorder=reorder)
        part_stamp(db_path, part, "2024-01-01")
        price = None if p % 3 == 2 else 100 + 37 * p
        if price is not None:
            catalog(stocked, "SUP-01", part, f"{price // 100}.{price % 100:02d}")
        for s, site in enumerate(sites):
            if (p + s) % 5 == 4:
                continue  # untracked at this site
            qty = (p * 5 + s * 7) % 13
            age = (p * 61 + s * 47) % 400
            on = (as_of - timedelta(days=age)).isoformat()
            receive(stocked, f"MOV-{p}-{s}", part, max(qty, 1), site=site)
            stamp(db_path, f"MOV-{p}-{s}", on)
            if qty == 0:
                adjust(stocked, f"ADJ-{p}-{s}", part, -1, site=site)
                stamp(db_path, f"ADJ-{p}-{s}", on)
            model.append(
                {
                    "part": part,
                    "site": site,
                    "balance": qty,
                    "reorder": reorder,
                    "price": price,
                    "age": age,
                    "status": _expected_status(qty, reorder),
                    "dead": qty > 0 and age >= 180,
                }
            )
    status, report = health(stocked)
    assert status == (1 if any(row["balance"] < row["reorder"] for row in model) else 0)
    assert report["line_count"] == len(model)
    assert report["units_on_hand"] == sum(row["balance"] for row in model)
    assert report["critical_count"] == sum(1 for row in model if row["balance"] < row["reorder"])
    assert report["stockout_count"] == sum(1 for row in model if row["status"] == "stockout")
    assert report["low_count"] == sum(1 for row in model if row["status"] == "low")
    assert report["empty_count"] == sum(1 for row in model if row["status"] == "empty")
    assert report["healthy_count"] == sum(1 for row in model if row["status"] == "healthy")
    assert report["dead_count"] == sum(1 for row in model if row["dead"])
    assert report["dead_units"] == sum(row["balance"] for row in model if row["dead"])
    assert report["value_cents"] == sum(
        row["balance"] * row["price"] for row in model if row["price"] is not None
    )
    assert report["dead_value_cents"] == sum(
        row["balance"] * row["price"] for row in model if row["dead"] and row["price"] is not None
    )
    assert report["excess_value_cents"] == sum(
        max(0, row["balance"] - row["reorder"]) * row["price"]
        for row in model
        if row["price"] is not None
    )
    assert report["unpriced_count"] == sum(1 for row in model if row["price"] is None)
    assert report["value_complete"] is False
    for row in model:
        line = line_of(report, row["part"], row["site"])
        assert line["balance"] == row["balance"], row
        assert line["status"] == row["status"], row
        assert line["critical"] is (row["balance"] < row["reorder"]), row
        assert line["deficit"] == max(0, row["reorder"] - row["balance"]), row
        assert line["surplus"] == max(0, row["balance"] - row["reorder"]), row
        assert line["days_since_movement"] == row["age"], row
        assert line["dead"] is row["dead"], row
        if row["price"] is None:
            assert line["value_cents"] is None, row
        else:
            assert line["value_cents"] == row["balance"] * row["price"], row
    for site in sites:
        own = [row for row in model if row["site"] == site]
        rollup = next(row for row in report["sites"] if row["site"] == site)
        assert rollup["line_count"] == len(own)
        assert rollup["units_on_hand"] == sum(row["balance"] for row in own)
        assert rollup["critical_count"] == sum(1 for row in own if row["balance"] < row["reorder"])
        assert rollup["dead_count"] == sum(1 for row in own if row["dead"])
        assert rollup["value_cents"] == sum(
            row["balance"] * row["price"] for row in own if row["price"] is not None
        )
    # Site-filtered views reconcile with the same model.
    for site in sites:
        own = [row for row in model if row["site"] == site]
        site_status, site_report = health(stocked, "--site", site)
        assert site_report["line_count"] == len(own)
        assert site_report["units_on_hand"] == sum(row["balance"] for row in own)
        assert site_status == (1 if any(r["balance"] < r["reorder"] for r in own) else 0)
        tracked = {row["part"] for row in own}
        assert {row["part"] for row in site_report["untracked_parts"]} == {
            f"PART-{p:02d}" for p in range(8)
        } - tracked


def test_generated_demand_grid_cover_and_risk(workshop: Runner, db_path: Path) -> None:
    """Parts issued at varied rates: cover and risk follow the formula."""
    cases = []
    for index, (balance, issued) in enumerate(
        [(90, 90), (45, 90), (14, 90), (200, 10), (5, 50), (30, 20), (12, 8), (7, 7)]
    ):
        part = f"DEM-{index:02d}"
        add_part(workshop, part, reorder=1)
        part_stamp(db_path, part, "2026-01-01")
        receive(workshop, f"MOV-{index:02d}", part, balance + issued)
        stamp(db_path, f"MOV-{index:02d}", "2026-05-01")
        consume(workshop, part, issued)
        stamp_kind(db_path, "issue", "2026-06-01", skip=index)
        cover = balance * 90 * 1000 // issued
        risk = "high" if cover <= 14_000 else "medium" if cover <= 45_000 else "low"
        if balance == 1:
            risk = "medium" if risk == "low" else risk  # low status floor
        cases.append((part, balance, issued, cover, risk))
    status, report = health(workshop)
    assert status == 0
    for part, balance, issued, cover, risk in cases:
        line = line_of(report, part)
        assert line["balance"] == balance, part
        assert line["net_demand_in_window"] == issued, part
        assert line["cover_milli_days"] == cover, part
        assert line["stockout_risk"] == risk, part


def test_all_movement_kinds_aggregate(workshop: Runner, db_path: Path) -> None:
    add_part(workshop, "PART-01", reorder=3)
    part_stamp(db_path, "PART-01", "2026-01-01")
    receive(workshop, "MOV-01", "PART-01", 40)
    stamp(db_path, "MOV-01", "2026-05-01")
    receive(workshop, "MOV-02", "PART-01", 10)
    stamp(db_path, "MOV-02", "2026-05-02")
    consume(workshop, "PART-01", 12)
    stamp_kind(db_path, "issue", "2026-05-10")
    ok(workshop, "part return MOV-03 --work-order WO-01 --part PART-01 --quantity 2")
    stamp(db_path, "MOV-03", "2026-05-11")
    adjust(workshop, "MOV-04", "PART-01", -5)
    stamp(db_path, "MOV-04", "2026-05-12")
    adjust(workshop, "MOV-05", "PART-01", 3)
    stamp(db_path, "MOV-05", "2026-05-13")
    _, report = health(workshop)
    line = line_of(report, "PART-01")
    assert line["balance"] == 40 + 10 - 12 + 2 - 5 + 3
    assert line["movements"] == 6
    assert line["received_quantity"] == 50
    assert line["issued_quantity"] == 12
    assert line["returned_quantity"] == 2
    assert line["adjustment_quantity"] == -2
    assert line["first_movement_on"] == "2026-05-01"
    assert line["last_movement_on"] == "2026-05-13"
    assert line["net_demand_in_window"] == 10


def test_same_part_dead_at_one_site_live_at_another(stocked: Runner, db_path: Path) -> None:
    add_site(stocked, "SITE-02")
    add_part(stocked, "PART-01", reorder=1)
    part_stamp(db_path, "PART-01", "2024-01-01")
    receive(stocked, "MOV-01", "PART-01", 6, site="SITE-01")
    stamp(db_path, "MOV-01", "2025-01-01")
    receive(stocked, "MOV-02", "PART-01", 6, site="SITE-02")
    stamp(db_path, "MOV-02", "2026-06-29")
    _, report = health(stocked)
    assert line_of(report, "PART-01", "SITE-01")["dead"] is True
    assert line_of(report, "PART-01", "SITE-02")["dead"] is False
    assert report["dead_count"] == 1
    assert report["part_count"] == 1
    assert report["line_count"] == 2
    sites = {row["site"]: row for row in report["sites"]}
    assert sites["SITE-01"]["dead_count"] == 1
    assert sites["SITE-02"]["dead_count"] == 0


@pytest.mark.parametrize(
    "healthy,total,health_bp",
    [(1, 3, 3333), (2, 3, 6667), (1, 6, 1667), (5, 6, 8333), (1, 8, 1250), (3, 8, 3750)],
)
def test_health_bp_rounding(
    stocked: Runner, db_path: Path, healthy: int, total: int, health_bp: int
) -> None:
    for index in range(total):
        part = f"PART-{index:02d}"
        add_part(stocked, part, reorder=5)
        part_stamp(db_path, part, "2026-01-01")
        qty = 9 if index < healthy else 5  # healthy vs low
        receive(stocked, f"MOV-{index:02d}", part, qty)
        stamp(db_path, f"MOV-{index:02d}", "2026-06-01")
    status, report = health(stocked)
    assert status == 0
    assert report["health_bp"] == health_bp
    assert report["sites"][0]["health_bp"] == health_bp


def test_extreme_as_of_dates(stocked: Runner, db_path: Path) -> None:
    add_part(stocked, "PART-01", reorder=1)
    part_stamp(db_path, "PART-01", "0001-01-01")
    receive(stocked, "MOV-01", "PART-01", 4)
    stamp(db_path, "MOV-01", "0001-01-02")
    status, report = health(
        stocked,
        as_of="0001-01-10",
    )
    assert status == 0
    line = line_of(report, "PART-01")
    assert line["balance"] == 4
    assert line["days_since_movement"] == 8
    # Far-future as-of: everything is dead, ages stay exact.
    _, report = health(stocked, as_of="9999-12-31")
    line = line_of(report, "PART-01")
    assert line["dead"] is True
    assert line["days_since_movement"] > 3_600_000


def test_leap_year_age_arithmetic(stocked: Runner, db_path: Path) -> None:
    add_part(stocked, "PART-01", reorder=1)
    part_stamp(db_path, "PART-01", "2024-01-01")
    receive(stocked, "MOV-01", "PART-01", 4)
    stamp(db_path, "MOV-01", "2024-02-29")
    _, report = health(stocked, as_of="2025-02-28")
    assert line_of(report, "PART-01")["days_since_movement"] == 365
    _, report = health(stocked, as_of="2024-03-01")
    assert line_of(report, "PART-01")["days_since_movement"] == 1


def test_demand_window_across_year_boundary(workshop: Runner, db_path: Path) -> None:
    add_part(workshop, "PART-01", reorder=1)
    part_stamp(db_path, "PART-01", "2025-01-01")
    receive(workshop, "MOV-01", "PART-01", 100)
    stamp(db_path, "MOV-01", "2025-06-01")
    consume(workshop, "PART-01", 20)
    stamp_kind(db_path, "issue", "2025-12-15")
    _, report = health(
        workshop,
        as_of="2026-01-15",
    )
    line = line_of(report, "PART-01")
    assert line["issued_in_window"] == 20
    assert line["cover_milli_days"] == 80 * 90 * 1000 // 20


def test_large_quantities_value_exactly(stocked: Runner, db_path: Path) -> None:
    add_supplier(stocked, "SUP-01", lead=5)
    add_part(stocked, "PART-01", reorder=1)
    part_stamp(db_path, "PART-01", "2026-01-01")
    catalog(stocked, "SUP-01", "PART-01", "99999.99")
    receive(stocked, "MOV-01", "PART-01", 1_000_000)
    stamp(db_path, "MOV-01", "2026-06-01")
    _, report = health(stocked)
    line = line_of(report, "PART-01")
    assert line["value_cents"] == 1_000_000 * 9_999_999
    assert report["value_cents"] == 1_000_000 * 9_999_999
    assert line["excess_value_cents"] == 999_999 * 9_999_999


def test_many_movements_aggregate_to_ledger_balance(stocked: Runner, db_path: Path) -> None:
    add_part(stocked, "PART-01", reorder=10)
    part_stamp(db_path, "PART-01", "2026-01-01")
    balance = 0
    for index in range(40):
        if index % 3 == 2 and balance >= 2:
            adjust(stocked, f"MOV-{index:02d}", "PART-01", -2)
            balance -= 2
        else:
            receive(stocked, f"MOV-{index:02d}", "PART-01", 3)
            balance += 3
        stamp(db_path, f"MOV-{index:02d}", f"2026-06-{index % 28 + 1:02d}")
    _, report = health(stocked)
    line = line_of(report, "PART-01")
    assert line["balance"] == balance
    assert line["movements"] == 40
    assert line["received_quantity"] + line["adjustment_quantity"] == balance


def test_untracked_consumption_creates_no_line(workshop: Runner, db_path: Path) -> None:
    add_part(workshop, "PART-01", reorder=5)
    part_stamp(db_path, "PART-01", "2026-01-01")
    consume(workshop, "PART-01", 3)  # never stocked: consumption ledger only
    status, report = health(workshop)
    assert status == 0
    assert report["lines"] == []
    assert report["untracked_count"] == 1
    assert report["critical_count"] == 0


def test_health_agrees_with_part_stock_low_flag(fleet: Runner) -> None:
    _, report = health(fleet)
    stock = ok(fleet, "part stock")["stock"]
    # part stock is current; fleet movements all predate AS_OF except
    # none, so balances agree line for line.
    by_key = {(row["part"], row["site"]): row for row in stock}
    for line in report["lines"]:
        row = by_key[(line["part"], line["site"])]
        assert row["balance"] == line["balance"]
        assert row["low"] is line["low"]
    low = ok(fleet, "part stock --low")["stock"]
    assert {(row["part"], row["site"]) for row in low} == {
        (line["part"], line["site"]) for line in report["lines"] if line["low"]
    }


def test_health_critical_is_subset_of_reorder_suggestions(fleet: Runner) -> None:
    _, report = health(fleet)
    status, payload, _ = fleet("purchase", "reorder", "--as-of", AS_OF)
    assert status == 1
    suggestions = {
        (row["part"], row["site"])
        for row in payload["reorder_report"]["suggestions"]  # type: ignore[index]
    }
    critical = {(line["part"], line["site"]) for line in report["lines"] if line["critical"]}
    low = {(line["part"], line["site"]) for line in report["lines"] if line["low"]}
    assert critical <= suggestions
    assert suggestions == low  # reorder fires at-or-below, health splits low out


def test_repricing_catalogue_revalues_stock(stocked: Runner, db_path: Path) -> None:
    add_supplier(stocked, "SUP-01", lead=5)
    add_part(stocked, "PART-01", reorder=1)
    part_stamp(db_path, "PART-01", "2026-01-01")
    catalog(stocked, "SUP-01", "PART-01", "2.00")
    receive(stocked, "MOV-01", "PART-01", 10)
    stamp(db_path, "MOV-01", "2026-06-01")
    _, report = health(stocked)
    assert report["value_cents"] == 2000
    catalog(stocked, "SUP-01", "PART-01", "3.50")
    _, report = health(stocked)
    assert report["value_cents"] == 3500


def test_dead_stock_ordering_ties_and_unpriced_last(stocked: Runner, db_path: Path) -> None:
    add_site(stocked, "SITE-02")
    add_supplier(stocked, "SUP-01", lead=5)
    seen: set[str] = set()
    for part, site, price in [
        ("PART-B", "SITE-01", "1.00"),
        ("PART-A", "SITE-02", "1.00"),
        ("PART-A", "SITE-01", "1.00"),
        ("PART-C", "SITE-01", None),
    ]:
        if part not in seen:
            seen.add(part)
            add_part(stocked, part, reorder=0)
            part_stamp(db_path, part, "2024-01-01")
            if price is not None:
                catalog(stocked, "SUP-01", part, price)
        receive(stocked, f"MOV-{part}-{site}", part, 5, site=site)
        stamp(db_path, f"MOV-{part}-{site}", "2025-01-01")
    _, report = health(stocked)
    order = [(row["site"], row["part"]) for row in report["dead_stock"]]
    assert order == [
        ("SITE-01", "PART-A"),
        ("SITE-01", "PART-B"),
        ("SITE-02", "PART-A"),
        ("SITE-01", "PART-C"),  # unpriced dead value sorts last
    ]


def test_movements_after_as_of_scoped_by_site(stocked: Runner, db_path: Path) -> None:
    add_site(stocked, "SITE-02")
    add_part(stocked, "PART-01", reorder=1)
    part_stamp(db_path, "PART-01", "2026-01-01")
    receive(stocked, "MOV-01", "PART-01", 5, site="SITE-01")
    stamp(db_path, "MOV-01", "2026-08-01")
    receive(stocked, "MOV-02", "PART-01", 5, site="SITE-02")
    stamp(db_path, "MOV-02", "2026-09-01")
    _, report = health(stocked)
    assert report["movements_after_as_of"] == 2
    _, report = health(stocked, "--site", "SITE-01")
    assert report["movements_after_as_of"] == 1
    _, report = health(stocked, "--site", "SITE-02")
    assert report["movements_after_as_of"] == 1


def test_first_last_movement_use_stamp_not_ledger_order(stocked: Runner, db_path: Path) -> None:
    add_part(stocked, "PART-01", reorder=1)
    part_stamp(db_path, "PART-01", "2026-01-01")
    receive(stocked, "MOV-01", "PART-01", 5)
    stamp(db_path, "MOV-01", "2026-06-20")
    receive(stocked, "MOV-02", "PART-01", 5)
    stamp(db_path, "MOV-02", "2026-03-01")  # entered later, stamped earlier
    _, report = health(stocked)
    line = line_of(report, "PART-01")
    assert line["first_movement_on"] == "2026-03-01"
    assert line["last_movement_on"] == "2026-06-20"
    assert line["days_since_movement"] == 10


def test_negative_balance_from_imported_ledger_still_reports(
    stocked: Runner, db_path: Path
) -> None:
    """The CLI cannot drive stock negative; a restored ledger might."""
    add_part(stocked, "PART-01", reorder=5)
    part_stamp(db_path, "PART-01", "2026-01-01")
    receive(stocked, "MOV-01", "PART-01", 2)
    stamp(db_path, "MOV-01", "2026-06-01")
    with sqlite3.connect(db_path) as conn:
        part_id = conn.execute("SELECT id FROM spare_parts WHERE code = 'PART-01'").fetchone()[0]
        site_id = conn.execute("SELECT id FROM sites WHERE code = 'SITE-01'").fetchone()[0]
        conn.execute(
            "INSERT INTO stock_movements(code, part_id, site_id, kind, quantity_delta,"
            " note, actor, created_at) VALUES ('MOV-X', ?, ?, 'adjustment', -5, '',"
            " 'import', '2026-06-02T12:00:00Z')",
            (part_id, site_id),
        )
    status, report = health(stocked)
    assert status == 1
    line = line_of(report, "PART-01")
    assert line["balance"] == -3
    assert line["status"] == "critical"
    assert line["deficit"] == 8
    assert line["dead"] is False
    assert report["units_on_hand"] == -3


def test_critical_and_dead_line_fails_and_lists_as_dead(stocked: Runner, db_path: Path) -> None:
    add_part(stocked, "PART-01", reorder=10)
    part_stamp(db_path, "PART-01", "2024-01-01")
    receive(stocked, "MOV-01", "PART-01", 3)
    stamp(db_path, "MOV-01", "2025-01-01")
    status, report = health(stocked)
    assert status == 1
    line = line_of(report, "PART-01")
    assert line["status"] == "critical"
    assert line["dead"] is True
    assert report["dead_count"] == 1
    assert [row["part"] for row in report["dead_stock"]] == ["PART-01"]


def test_rollup_carries_dead_value_and_on_order(ordering: Runner, db_path: Path) -> None:
    add_part(ordering, "DEAD-01", reorder=0)
    part_stamp(db_path, "DEAD-01", "2024-01-01")
    catalog(ordering, "SUP-01", "DEAD-01", "2.00")
    receive(ordering, "MOV-02", "DEAD-01", 10)
    stamp(db_path, "MOV-02", "2025-01-01")
    place_order(ordering, "PO-01", "PART-01", 7)
    _, report = health(ordering)
    rollup = report["sites"][0]
    assert rollup["site"] == "SITE-01"
    assert rollup["dead_value_cents"] == 2000
    assert rollup["dead_count"] == 1
    assert rollup["on_order_quantity"] == 7
    assert rollup["value_cents"] == 3 * 400 + 2000
    assert rollup["excess_value_cents"] == 2000
    assert rollup["unpriced_count"] == 0
    assert rollup["critical_count"] == 1
    assert rollup["healthy_count"] == 1
    assert rollup["health_bp"] == 5000


def test_fleet_rollup_omits_sites_without_stock(stocked: Runner, db_path: Path) -> None:
    add_site(stocked, "SITE-02")
    add_part(stocked, "PART-01", reorder=1)
    part_stamp(db_path, "PART-01", "2026-01-01")
    receive(stocked, "MOV-01", "PART-01", 5)
    stamp(db_path, "MOV-01", "2026-06-01")
    _, report = health(stocked)
    assert [row["site"] for row in report["sites"]] == ["SITE-01"]
    assert report["site_count"] == 1
    _, report = health(stocked, "--site", "SITE-02")
    assert [row["site"] for row in report["sites"]] == ["SITE-02"]
    assert report["sites"][0]["line_count"] == 0
    assert report["site_count"] == 0


def test_untracked_parts_sorted_with_reorder_points(stocked: Runner, db_path: Path) -> None:
    for part, reorder in [("PART-C", 3), ("PART-A", 1), ("PART-B", 2)]:
        add_part(stocked, part, reorder=reorder)
        part_stamp(db_path, part, "2026-01-01")
    _, report = health(stocked)
    assert [(row["part"], row["reorder_point"]) for row in report["untracked_parts"]] == [
        ("PART-A", 1),
        ("PART-B", 2),
        ("PART-C", 3),
    ]
    assert report["untracked_count"] == 3


def test_demand_is_scoped_to_the_line_site(workshop: Runner, db_path: Path) -> None:
    add_site(workshop, "SITE-02")
    add_part(workshop, "PART-01", reorder=1)
    part_stamp(db_path, "PART-01", "2026-01-01")
    receive(workshop, "MOV-01", "PART-01", 100, site="SITE-01")
    stamp(db_path, "MOV-01", "2026-05-01")
    receive(workshop, "MOV-02", "PART-01", 100, site="SITE-02")
    stamp(db_path, "MOV-02", "2026-05-01")
    consume(workshop, "PART-01", 30)  # draws SITE-01 stock (asset's site)
    stamp_kind(db_path, "issue", "2026-06-01")
    _, report = health(workshop)
    assert line_of(report, "PART-01", "SITE-01")["net_demand_in_window"] == 30
    assert line_of(report, "PART-01", "SITE-02")["net_demand_in_window"] == 0
    assert line_of(report, "PART-01", "SITE-02")["cover_milli_days"] is None


@pytest.mark.parametrize(
    "balance,issued,cover",
    [(10, 3, 300_000), (10, 7, 128_571), (1, 3, 30_000), (2, 7, 25_714), (100, 33, 272_727)],
)
def test_cover_milli_days_truncates(
    workshop: Runner, db_path: Path, balance: int, issued: int, cover: int
) -> None:
    add_part(workshop, "PART-01", reorder=0)
    part_stamp(db_path, "PART-01", "2026-01-01")
    receive(workshop, "MOV-01", "PART-01", balance + issued)
    stamp(db_path, "MOV-01", "2026-05-01")
    consume(workshop, "PART-01", issued)
    stamp_kind(db_path, "issue", "2026-06-01")
    _, report = health(workshop)
    assert line_of(report, "PART-01")["cover_milli_days"] == cover


@pytest.mark.parametrize(
    "dead_value,live_value,dead_bp",
    [(100, 300, 2500), (100, 200, 3333), (200, 100, 6667), (1, 2, 3333), (50, 50, 5000)],
)
def test_dead_value_bp_rounding(
    stocked: Runner, db_path: Path, dead_value: int, live_value: int, dead_bp: int
) -> None:
    add_supplier(stocked, "SUP-01", lead=5)
    for part, cents, on in [
        ("DEAD-01", dead_value, "2025-01-01"),
        ("LIVE-01", live_value, "2026-06-01"),
    ]:
        add_part(stocked, part, reorder=0)
        part_stamp(db_path, part, "2024-01-01")
        catalog(stocked, "SUP-01", part, f"{cents // 100}.{cents % 100:02d}")
        receive(stocked, f"MOV-{part}", part, 1)
        stamp(db_path, f"MOV-{part}", on)
    _, report = health(stocked)
    assert report["dead_value_cents"] == dead_value
    assert report["value_cents"] == dead_value + live_value
    assert report["dead_value_bp"] == dead_bp


def test_max_window_reaches_back_years(workshop: Runner, db_path: Path) -> None:
    add_part(workshop, "PART-01", reorder=1)
    part_stamp(db_path, "PART-01", "2020-01-01")
    receive(workshop, "MOV-01", "PART-01", 100)
    stamp(db_path, "MOV-01", "2020-06-01")
    consume(workshop, "PART-01", 10)
    stamp_kind(db_path, "issue", "2020-07-01")
    _, report = health(workshop, "--window-days", "3650")
    line = line_of(report, "PART-01")
    assert line["issued_in_window"] == 10
    assert line["cover_milli_days"] == 90 * 3650 * 1000 // 10
    _, report = health(workshop)  # default 90 days sees no demand
    assert line_of(report, "PART-01")["issued_in_window"] == 0


def test_stocked_only_after_as_of_is_untracked_then_tracked(stocked: Runner, db_path: Path) -> None:
    add_part(stocked, "PART-01", reorder=5)
    part_stamp(db_path, "PART-01", "2026-01-01")
    receive(stocked, "MOV-01", "PART-01", 2)
    stamp(db_path, "MOV-01", "2026-07-10")
    status, report = health(stocked)
    assert status == 0
    assert report["lines"] == []
    assert report["untracked_count"] == 1
    status, report = health(stocked, as_of="2026-07-10")
    assert status == 1
    assert report["untracked_count"] == 0
    assert line_of(report, "PART-01")["status"] == "critical"


@pytest.mark.parametrize(
    "dead_days,dead", [(1, True), (29, True), (30, True), (31, False), (365, False)]
)
def test_dead_days_sweep(stocked: Runner, db_path: Path, dead_days: int, dead: bool) -> None:
    add_part(stocked, "PART-01", reorder=0)
    part_stamp(db_path, "PART-01", "2026-01-01")
    receive(stocked, "MOV-01", "PART-01", 5)
    stamp(db_path, "MOV-01", "2026-05-31")  # exactly 30 days before AS_OF
    _, report = health(stocked, "--dead-days", str(dead_days))
    assert line_of(report, "PART-01")["dead"] is dead
    assert report["dead_count"] == (1 if dead else 0)


@pytest.mark.parametrize(
    "site,exit_code,critical",
    [(None, 1, 2), ("SITE-01", 0, 0), ("SITE-02", 1, 1), ("SITE-03", 1, 1)],
)
def test_exit_code_follows_site_scope(
    fleet: Runner, site: str | None, exit_code: int, critical: int
) -> None:
    extra = ("--site", site) if site else ()
    status, report = health(fleet, *extra)
    assert status == exit_code
    assert report["critical_count"] == critical


def test_as_of_before_site_stock_existed(stocked: Runner, db_path: Path) -> None:
    add_part(stocked, "PART-01", reorder=5)
    part_stamp(db_path, "PART-01", "2026-06-01")
    receive(stocked, "MOV-01", "PART-01", 2)
    stamp(db_path, "MOV-01", "2026-06-02")
    status, report = health(stocked, as_of="2026-05-01")
    assert status == 0
    assert report["lines"] == []
    assert report["untracked_parts"] == []  # part did not exist yet either
    assert report["movements_after_as_of"] == 1
    assert report["sites"] == []
    status, report = health(stocked, "--site", "SITE-01", as_of="2026-05-01")
    assert status == 0
    assert report["sites"][0]["line_count"] == 0


def test_two_parts_same_site_independent_bands(stocked: Runner, db_path: Path) -> None:
    add_supplier(stocked, "SUP-01", lead=5)
    for part, reorder, qty, price in [
        ("PART-A", 10, 30, "1.00"),
        ("PART-B", 10, 2, "50.00"),
    ]:
        add_part(stocked, part, reorder=reorder)
        part_stamp(db_path, part, "2026-01-01")
        catalog(stocked, "SUP-01", part, price)
        receive(stocked, f"MOV-{part}", part, qty)
        stamp(db_path, f"MOV-{part}", "2026-06-01")
    status, report = health(stocked)
    assert status == 1
    assert line_of(report, "PART-A")["status"] == "healthy"
    assert line_of(report, "PART-A")["value_cents"] == 3000
    assert line_of(report, "PART-B")["status"] == "critical"
    assert line_of(report, "PART-B")["value_cents"] == 10000
    assert report["value_cents"] == 13000
    assert report["excess_value_cents"] == 2000
    assert report["units_on_hand"] == 32
    # Worst line first even though it holds most of the value.
    assert report["lines"][0]["part"] == "PART-B"


def test_window_and_dead_days_echoed_in_report(stocked: Runner) -> None:
    _, report = health(stocked, "--dead-days", "45", "--window-days", "30")
    assert report["dead_days"] == 45
    assert report["window_days"] == 30


def test_part_with_only_adjustments_is_tracked(stocked: Runner, db_path: Path) -> None:
    add_part(stocked, "PART-01", reorder=2)
    part_stamp(db_path, "PART-01", "2026-01-01")
    adjust(stocked, "MOV-01", "PART-01", 7)
    stamp(db_path, "MOV-01", "2026-06-01")
    _, report = health(stocked)
    line = line_of(report, "PART-01")
    assert line["balance"] == 7
    assert line["received_quantity"] == 0
    assert line["adjustment_quantity"] == 7
    assert line["status"] == "healthy"
    assert report["untracked_count"] == 0


@pytest.mark.parametrize(
    "qty,reorder,status", [(3, 3, "low"), (4, 3, "healthy"), (2, 3, "critical")]
)
def test_adjustment_can_move_line_between_bands(
    stocked: Runner, db_path: Path, qty: int, reorder: int, status: str
) -> None:
    add_part(stocked, "PART-01", reorder=reorder)
    part_stamp(db_path, "PART-01", "2026-01-01")
    receive(stocked, "MOV-01", "PART-01", 10)
    stamp(db_path, "MOV-01", "2026-06-01")
    adjust(stocked, "MOV-02", "PART-01", qty - 10)
    stamp(db_path, "MOV-02", "2026-06-02")
    _, report = health(stocked)
    assert line_of(report, "PART-01")["status"] == status


def test_dead_stock_excludes_stockout_and_empty(stocked: Runner, db_path: Path) -> None:
    for part, reorder in [("OUT-01", 5), ("EMPTY-01", 0), ("DEAD-01", 0)]:
        add_part(stocked, part, reorder=reorder)
        part_stamp(db_path, part, "2024-01-01")
        receive(stocked, f"MOV-{part}", part, 3)
        stamp(db_path, f"MOV-{part}", "2025-01-01")
        if part != "DEAD-01":
            adjust(stocked, f"ADJ-{part}", part, -3)
            stamp(db_path, f"ADJ-{part}", "2025-01-02")
    status, report = health(stocked)
    assert status == 1
    assert [row["part"] for row in report["dead_stock"]] == ["DEAD-01"]
    assert report["dead_units"] == 3


def test_health_report_json_top_level_key(stocked: Runner) -> None:
    status, payload, _ = stocked("part", "stock-health", "--as-of", AS_OF)
    assert status == 0
    assert set(payload) == {"stock_health"}  # type: ignore[arg-type]


def test_supplier_lead_override_beats_supplier_default(workshop: Runner, db_path: Path) -> None:
    add_supplier(workshop, "SUP-01", lead=90)
    add_part(workshop, "PART-01", reorder=1)
    part_stamp(db_path, "PART-01", "2026-01-01")
    catalog(workshop, "SUP-01", "PART-01", "5.00", lead=3)
    receive(workshop, "MOV-01", "PART-01", 100)
    stamp(db_path, "MOV-01", "2026-05-01")
    consume(workshop, "PART-01", 90)
    stamp_kind(db_path, "issue", "2026-06-01")
    _, report = health(workshop)
    line = line_of(report, "PART-01")
    assert line["lead_time_days"] == 3
    assert line["cover_milli_days"] == 10_000
    # Cover exceeds the 3-day lead but is within 45: medium, not high.
    assert line["stockout_risk"] == "medium"
