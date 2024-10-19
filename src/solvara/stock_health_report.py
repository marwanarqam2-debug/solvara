"""Stock-health aggregation: per-site rollup and fleet totals.

Line derivation (balances, ageing, valuation, risk) lives in
``stock_health``; this module sorts the lines worst-first, rolls
them up per site and totals the fleet. The CLI exits 1 when
``critical_count`` is non-zero -- any line strictly below its
reorder point, stockouts included. Sitting exactly on the reorder
point is ``low``, matching ``part stock``'s flag, but does not by
itself fail the report, and dead stock alone never fails it either:
tied-up value is reported, not treated as an outage.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta

from solvara import stock_health as health
from solvara import validate
from solvara.render import Payload
from solvara.sites import check_site_filter
from solvara.store import Store
from solvara.timeutil import parse_day
from solvara.units import ratio_bp


def _count(lines: list[Payload], pred: Callable[[Payload], bool]) -> int:
    return sum(1 for line in lines if pred(line))


def _total(lines: list[Payload], key: str) -> int:
    return sum(int(line[key] or 0) for line in lines)


def _by_status(lines: list[Payload], name: str) -> int:
    return _count(lines, lambda line: line["status"] == name)


def _rollup(site: str, own: list[Payload]) -> Payload:
    return {
        "site": site,
        "line_count": len(own),
        "units_on_hand": _total(own, "balance"),
        "critical_count": _count(own, lambda line: bool(line["critical"])),
        "stockout_count": _by_status(own, "stockout"),
        "low_count": _by_status(own, "low"),
        "healthy_count": _by_status(own, "healthy"),
        "dead_count": _count(own, lambda line: bool(line["dead"])),
        "dead_units": sum(int(line["balance"]) for line in own if line["dead"]),
        "value_cents": _total(own, "value_cents"),
        "dead_value_cents": _total(own, "dead_value_cents"),
        "excess_value_cents": _total(own, "excess_value_cents"),
        "unpriced_count": _count(own, lambda line: line["value_cents"] is None),
        "on_order_quantity": _total(own, "on_order_quantity"),
        "health_bp": ratio_bp(_by_status(own, "healthy"), len(own)),
    }


def stock_health(
    store: Store,
    *,
    as_of: str,
    site_code: str | None = None,
    dead_days: int = 180,
    window_days: int = 90,
) -> Payload:
    """Stock health snapshot; see ``stock_health`` for the line rules."""
    day = parse_day(as_of, "as_of")
    dead_days = health.require_days(dead_days, "dead_days")
    window_days = health.require_days(window_days, "window_days")
    site = validate.optional_code(site_code, "site")
    check_site_filter(store, site)
    # Demand window is (as_of - window_days, as_of]; before year 1 the
    # sentinel sorts before every stored stamp, keeping all history.
    start = (
        (day - timedelta(days=window_days)).isoformat()
        if day.toordinal() > window_days
        else "0000-00-00"
    )
    catalog = health.best_catalog(store)
    on_order = health.on_order(store, day.isoformat())
    lines = [
        health.build_line(
            row,
            day,
            dead_days,
            window_days,
            catalog.get(int(row["part_id"])),
            on_order.get((int(row["part_id"]), int(row["site_id"])), 0),
        )
        for row in health.line_rows(store, site, day.isoformat(), start)
    ]
    lines.sort(
        key=lambda line: (
            health.STATUS_RANK[str(line["status"])],
            -int(line["deficit"]),
            str(line["site"]),
            str(line["part"]),
        )
    )
    dead_lines = sorted(
        (line for line in lines if line["dead"]),
        key=lambda line: (
            -int(line["dead_value_cents"] or 0),
            str(line["site"]),
            str(line["part"]),
        ),
    )
    by_site: dict[str, list[Payload]] = {}
    for line in lines:
        by_site.setdefault(str(line["site"]), []).append(line)
    if site is not None:
        by_site.setdefault(site, [])
    untracked = health.untracked(store, site, day.isoformat())
    value = _total(lines, "value_cents")
    dead_value = _total(lines, "dead_value_cents")
    unpriced = _count(lines, lambda line: line["value_cents"] is None)
    return {
        "as_of": day.isoformat(),
        "site": site,
        "dead_days": dead_days,
        "window_days": window_days,
        "lines": lines,
        "dead_stock": dead_lines,
        "sites": [_rollup(name, by_site[name]) for name in sorted(by_site)],
        "untracked_parts": untracked,
        "line_count": len(lines),
        "site_count": len({str(line["site"]) for line in lines}),
        "part_count": len({str(line["part"]) for line in lines}),
        "units_on_hand": _total(lines, "balance"),
        "critical_count": _count(lines, lambda line: bool(line["critical"])),
        "stockout_count": _by_status(lines, "stockout"),
        "low_count": _by_status(lines, "low"),
        "empty_count": _by_status(lines, "empty"),
        "healthy_count": _by_status(lines, "healthy"),
        "uncovered_critical_count": _count(
            lines,
            lambda line: bool(line["critical"]) and not line["covered_by_open_order"],
        ),
        "dead_count": len(dead_lines),
        "dead_units": sum(int(line["balance"]) for line in dead_lines),
        "value_cents": value,
        "dead_value_cents": dead_value,
        "excess_value_cents": _total(lines, "excess_value_cents"),
        "dead_value_bp": ratio_bp(dead_value, value),
        "unpriced_count": unpriced,
        "value_complete": unpriced == 0,
        "on_order_quantity": _total(lines, "on_order_quantity"),
        "untracked_count": len(untracked),
        "movements_after_as_of": health.after_as_of(store, site, day.isoformat()),
        "health_bp": ratio_bp(_by_status(lines, "healthy"), len(lines)),
    }
