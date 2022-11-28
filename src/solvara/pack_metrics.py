"""Portfolio KPI computation behind report-pack snapshots.

Every figure is computed live from recorded data at generation time
and then frozen into ``pack_lines``; this module owns the arithmetic
so a pack, a rollup and the underlying reports can never disagree.
Energy and availability reuse ``reporting.fleet_performance`` (with
rated-weighted fleet ratios), budget totals reuse
``budget_reports.budget_variance`` summed over approved/locked
budgets whose year the pack period touches, and capacity/open-item/
rent/orphan totals reuse the portfolio rollup judged at period end.
"""

from __future__ import annotations

from datetime import date, timedelta

from solvara import budget_reports, competency_matrix, portfolio, reporting, training_reports
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import day_bounds, format_instant
from solvara.units import half_up_div

Line = tuple[str, str, int, str]


def _weighted_bp(sites: list[Payload], bp_key: str, weight_key: str) -> int | None:
    """Rated-weighted mean of per-site basis points, half-up once."""
    numerator = 0
    denominator = 0
    for site in sites:
        bp = site[bp_key]
        weight = int(site[weight_key])
        if bp is None or weight <= 0:
            continue
        numerator += int(bp) * weight
        denominator += weight
    return half_up_div(numerator, denominator) if denominator else None


def _capacity_lines(fleet: Payload, site_count: int) -> list[Line]:
    lines: list[Line] = [
        ("capacity", "sites_total", site_count, "count"),
        ("capacity", "sites_operating", int(fleet["operating_sites"]), "count"),
        ("capacity", "assets_total", int(fleet["assets"]), "count"),
        ("capacity", "operating_assets", int(fleet["operating_assets"]), "count"),
        ("capacity", "installed_rated_w", int(fleet["installed_rated_w"]), "W"),
        ("capacity", "operating_rated_w", int(fleet["operating_rated_w"]), "W"),
        ("capacity", "storage_capacity_wh", int(fleet["storage_capacity_wh"]), "Wh"),
    ]
    if fleet["operating_bp"] is not None:
        lines.append(("capacity", "operating_bp", int(fleet["operating_bp"]), "bp"))
    by_kind: dict[str, dict[str, int]] = fleet["capacity_by_kind"]  # type: ignore[assignment]
    for kind in portfolio.ASSET_KINDS:
        lines.append((f"capacity_{kind}", "installed_w", by_kind[kind]["installed_w"], "W"))
        lines.append((f"capacity_{kind}", "operating_w", by_kind[kind]["operating_w"], "W"))
        lines.append((f"capacity_{kind}", "assets", by_kind[kind]["assets"], "count"))
    return lines


def _energy_lines(store: Store, start: date, end: date) -> list[Line]:
    start_at, _ = day_bounds(start)
    end_at, _ = day_bounds(end)
    fleet = reporting.fleet_performance(store, start=start_at, end=end_at)
    sites: list[Payload] = list(fleet["sites"])
    lines: list[Line] = [
        ("energy", "generation_wh", int(fleet["generation_wh"]), "Wh"),
        ("energy", "export_wh", int(fleet["export_wh"]), "Wh"),
        ("energy", "import_wh", int(fleet["import_wh"]), "Wh"),
        ("energy", "partial_metering", 1 if fleet["partial"] else 0, "flag"),
    ]
    factor = _weighted_bp(sites, "capacity_factor_bp", "operating_rated_w")
    if factor is not None:
        lines.append(("energy", "capacity_factor_bp", factor, "bp"))
    availability = _weighted_bp(sites, "availability_bp", "installed_rated_w")
    if availability is not None:
        lines.append(("energy", "availability_bp", availability, "bp"))
    settled = store.fetch_one(
        "SELECT COUNT(*) AS n, COALESCE(SUM(export_wh), 0) AS export_wh,"
        " COALESCE(SUM(import_wh), 0) AS import_wh,"
        " COALESCE(SUM(net_cents), 0) AS net_cents FROM settlements"
        " WHERE status = 'finalized' AND period_start >= ? AND period_end <= ?",
        (format_instant(start_at), format_instant(end_at)),
    )
    settled = settled or {"n": 0, "export_wh": 0, "import_wh": 0, "net_cents": 0}
    lines += [
        ("settlements", "finalized_count", int(settled["n"]), "count"),
        ("settlements", "export_wh", int(settled["export_wh"]), "Wh"),
        ("settlements", "import_wh", int(settled["import_wh"]), "Wh"),
        ("settlements", "net_cents", int(settled["net_cents"]), "cents"),
    ]
    return lines


def _finance_lines(store: Store, fleet: Payload, start: date, end: date) -> list[Line]:
    last_day = end - timedelta(days=1)
    budgets = store.fetch_all(
        "SELECT code FROM budgets WHERE status IN ('approved','locked')"
        " AND year >= ? AND year <= ? ORDER BY code",
        (start.year, last_day.year),
    )
    allocated = actual = variance = 0
    for budget in budgets:
        report = budget_reports.budget_variance(
            store, str(budget["code"]), as_of=last_day.isoformat()
        )
        allocated += int(report["allocated_to_date_cents"])
        actual += int(report["actual_cents"])
        variance += int(report["variance_cents"])
    return [
        ("finance", "overdue_rent_cents", int(fleet["overdue_rent_cents"]), "cents"),
        ("finance", "overdue_rent_count", int(fleet["overdue_rent_count"]), "count"),
        ("finance", "budgets_checked", len(budgets), "count"),
        ("finance", "budget_allocated_to_date_cents", allocated, "cents"),
        ("finance", "budget_actual_cents", actual, "cents"),
        ("finance", "budget_variance_cents", variance, "cents"),
    ]


def _people_and_safety_lines(store: Store, fleet: Payload, start: date, end: date) -> list[Line]:
    start_at, _ = day_bounds(start)
    end_at, _ = day_bounds(end)
    incidents = store.fetch_one(
        "SELECT COUNT(*) AS n,"
        " SUM(CASE WHEN severity = 'critical' THEN 1 ELSE 0 END) AS critical"
        " FROM safety_incidents WHERE occurred_at >= ? AND occurred_at < ?",
        (format_instant(start_at), format_instant(end_at)),
    )
    matrix = competency_matrix.matrix(store, as_of=end.isoformat())
    stats = training_reports.course_stats(store, as_of=end.isoformat())
    crew = store.fetch_one(
        "SELECT SUM(CASE WHEN status = 'active' THEN 1 ELSE 0 END) AS active" " FROM crew_members"
    )
    audit = portfolio.audit_slice(store, start=start_at, end=end_at)
    lines: list[Line] = [
        ("operations", "open_work_orders", int(fleet["open_work_orders"]), "count"),
        ("operations", "open_faults", int(fleet["open_faults"]), "count"),
        ("operations", "open_alarms", int(fleet["open_alarms"]), "count"),
        ("operations", "orphan_assets", int(fleet["orphan_count"]), "count"),
        ("safety", "incidents_in_period", int(incidents["n"]) if incidents else 0, "count"),
        (
            "safety",
            "critical_incidents_in_period",
            int(incidents["critical"] or 0) if incidents else 0,
            "count",
        ),
        ("safety", "open_incidents", int(fleet["open_incidents"]), "count"),
        ("people", "crew_active", int(crew["active"] or 0) if crew else 0, "count"),
        ("people", "competency_cells", int(matrix["cell_count"]), "count"),
        ("people", "competency_satisfied", int(matrix["satisfied_count"]), "count"),
        ("people", "competency_gaps", int(matrix["gap_count"]), "count"),
        ("people", "training_valid_passes", int(stats["valid_passes"]), "count"),
        ("people", "training_expired_passes", int(stats["expired_passes"]), "count"),
        ("audit", "entries_in_period", int(audit["total"]), "count"),
        ("audit", "distinct_actors", len(list(audit["by_actor"])), "count"),
    ]
    if matrix["coverage_bp"] is not None:
        lines.append(("people", "competency_coverage_bp", int(matrix["coverage_bp"]), "bp"))
    return lines


def compute_lines(store: Store, *, start: date, end: date) -> list[Line]:
    """Every snapshot line for the half-open pack period [start, end)."""
    roll = portfolio.rollup(store, as_of=end.isoformat())
    fleet: Payload = roll["fleet"]  # type: ignore[assignment]
    lines = _capacity_lines(fleet, int(roll["site_count"]))
    lines += _energy_lines(store, start, end)
    lines += _finance_lines(store, fleet, start, end)
    lines += _people_and_safety_lines(store, fleet, start, end)
    return sorted(lines)
