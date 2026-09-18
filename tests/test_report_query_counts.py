"""Report query counts stay constant as row counts grow.

The fleet reports used to fetch child rows per parent row (sessions
and faults per charger, lines and receipts per order, wells and
readings per plant, variance per budget). These tests pin the
batched behaviour: with several parents seeded, each report issues
a small constant number of SELECT statements.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from solvara import budget_reports, ev_reports, geo_reports, procurement_reports
from solvara.render import Payload
from solvara.store import Store
from tests.conftest import Runner, ok
from tests.test_budgets import add_budget


def _count_selects(store: Store, call: Callable[[], Payload]) -> tuple[Payload, int]:
    statements: list[str] = []
    store.conn.set_trace_callback(statements.append)
    try:
        result = call()
    finally:
        store.conn.set_trace_callback(None)
    selects = [s for s in statements if s.lstrip().upper().startswith("SELECT")]
    return result, len(selects)


def test_overspend_report_queries_do_not_grow_with_budgets(seeded: Runner, db_path: Path) -> None:
    for index in range(1, 6):
        if index > 1:
            ok(
                seeded,
                f"site add SITE-0{index} --name Field{index} --kind solar --grid-limit-kw 100",
            )
        add_budget(seeded, code=f"BUD-0{index}", amount="1200", extra=f"--site SITE-0{index}")
        ok(seeded, f"budget allocate BUD-0{index} --category labour --month 1 --amount-usd 1200")
        ok(seeded, f"budget approve BUD-0{index}", actor="finance.lead")
    with Store(db_path) as store:
        report, selects = _count_selects(
            store, lambda: budget_reports.overspend_report(store, year=2026, as_of="2026-01-31")
        )
    assert report["budgets_checked"] == 5
    assert selects <= 4


def test_fleet_reports_issue_constant_queries(seeded: Runner, db_path: Path) -> None:
    with Store(db_path) as store:
        _, selects = _count_selects(
            store,
            lambda: procurement_reports.supplier_performance(store, as_of="2026-01-31"),
        )
        assert selects <= 5
        _, selects = _count_selects(
            store, lambda: procurement_reports.reorder_suggestions(store, as_of="2026-01-31")
        )
        assert selects <= 5
        _, selects = _count_selects(
            store, lambda: procurement_reports.overdue_orders(store, as_of="2026-01-31")
        )
        assert selects <= 4
        _, selects = _count_selects(store, lambda: geo_reports.decline_report(store))
        assert selects <= 5
        _, selects = _count_selects(store, lambda: geo_reports.compliance_report(store))
        assert selects <= 5
        _, selects = _count_selects(
            store,
            lambda: ev_reports.charger_utilisation(store, from_on="2026-01-01", to_on="2026-01-31"),
        )
        assert selects <= 6
