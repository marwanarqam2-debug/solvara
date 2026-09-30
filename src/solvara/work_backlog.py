"""Work-order backlog aging: open work by age band, status and priority.

``work list`` shows the open queue row by row and ``report`` counts
it; neither says how long it has waited or what it should cost.
This read-only report ages every open work order (``open``,
``in_progress``, ``on_hold`` -- the fleet reports' open set;
completed/cancelled work is history) as of a date, bucketed 0-7,
8-30, 31-60, 61-90 and over 90 days, cross-cut by status, priority,
kind, site and asset.

Age is whole days from the scheduled start when set -- when the
work was due to begin, so a preventive order generated ahead of its
due date only ages once its lead window opens -- else from
creation, so unscheduled corrective work ages from when raised.
The basis is named per item (``age_basis``) for audit. Work dated
after ``as_of`` clamps to age zero, flagged ``future_dated``.
Separately, a scheduled end before ``as_of`` is overdue by the days
since it; ending on ``as_of`` is due that day, not overdue.

Cost exposure uses the costing semantics: estimated entries still
awaiting actuals, actual meaning actual plus approved, void
excluded. Exposure is estimated plus actual -- the forecast total
still attached to the backlog -- in exact cents. Orders with no
non-void entry count as ``unpriced``, so zero is never read as free.

One batched query (orders joined to asset/site, cost totals in a
subquery) feeds the report, plus a site lookup for ``--site``.
"""

from __future__ import annotations

from datetime import date

from solvara.maintenance import PRIORITIES, WORK_KINDS
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import format_cents, half_up_div, mean_int, ratio_bp, require_non_negative
from solvara.validate import optional_code

OPEN_STATUSES = ("open", "in_progress", "on_hold")
BANDS: tuple[tuple[str, int, int | None], ...] = (
    ("0_7", 0, 7),
    ("8_30", 8, 30),
    ("31_60", 31, 60),
    ("61_90", 61, 90),
    ("over_90", 91, None),
)
DEFAULT_MAX_AGE_DAYS = 90
DEFAULT_OLDEST_LIMIT = 10

_SQL = (
    "SELECT work_orders.code, work_orders.title, work_orders.kind,"
    " work_orders.priority, work_orders.status, work_orders.requires_permit,"
    " work_orders.scheduled_start, work_orders.scheduled_end,"
    " work_orders.assigned_to, work_orders.created_at,"
    " assets.code AS asset_code, sites.code AS site_code,"
    " COALESCE(costs.estimated_cents, 0) AS estimated_cents,"
    " COALESCE(costs.actual_cents, 0) AS actual_cents,"
    " COALESCE(costs.approved_cents, 0) AS approved_cents,"
    " COALESCE(costs.entries, 0) AS cost_entries"
    " FROM work_orders"
    " JOIN assets ON assets.id = work_orders.asset_id"
    " JOIN sites ON sites.id = assets.site_id"
    " LEFT JOIN ("
    "  SELECT work_order_id,"
    "   SUM(CASE WHEN status = 'estimated' THEN amount_cents ELSE 0 END)"
    "    AS estimated_cents,"
    "   SUM(CASE WHEN status IN ('actual', 'approved') THEN amount_cents"
    "    ELSE 0 END) AS actual_cents,"
    "   SUM(CASE WHEN status = 'approved' THEN amount_cents ELSE 0 END)"
    "    AS approved_cents,"
    "   SUM(CASE WHEN status != 'void' THEN 1 ELSE 0 END) AS entries"
    "  FROM cost_entries GROUP BY work_order_id"
    " ) AS costs ON costs.work_order_id = work_orders.id"
    " WHERE work_orders.status IN ('open', 'in_progress', 'on_hold')"
    " AND (? IS NULL OR sites.code = ?)"
    " ORDER BY work_orders.code"
)


def _band(age_days: int) -> str:
    for name, _low, high in BANDS:
        if high is None or age_days <= high:
            return name
    raise AssertionError("unreachable: last band is open-ended")


def _median(values: list[int]) -> int | None:
    if not values:
        return None
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return half_up_div(ordered[middle - 1] + ordered[middle], 2)


def _item(row: Row, as_of: date, max_age_days: int) -> Payload:
    scheduled_start = row["scheduled_start"]
    basis_at = str(scheduled_start) if scheduled_start else str(row["created_at"])
    basis_day = parse_day(basis_at[:10], "age_basis")
    raw_age = (as_of - basis_day).days
    age = max(0, raw_age)
    scheduled_end = row["scheduled_end"]
    days_overdue = (
        max(0, (as_of - parse_day(str(scheduled_end)[:10], "scheduled_end")).days)
        if scheduled_end
        else 0
    )
    estimated = int(row["estimated_cents"])
    actual = int(row["actual_cents"])
    exposure = estimated + actual
    return {
        "code": row["code"],
        "asset": row["asset_code"],
        "site": row["site_code"],
        "title": row["title"],
        "kind": row["kind"],
        "priority": row["priority"],
        "status": row["status"],
        "assigned_to": row["assigned_to"],
        "requires_permit": bool(row["requires_permit"]),
        "scheduled_start": scheduled_start,
        "scheduled_end": scheduled_end,
        "created_at": row["created_at"],
        "age_basis": "scheduled_start" if scheduled_start else "created_at",
        "basis_at": basis_at,
        "age_days": age,
        "band": _band(age),
        "future_dated": raw_age < 0,
        "overdue": days_overdue > 0,
        "days_overdue": days_overdue,
        "estimated_cents": estimated,
        "actual_cents": actual,
        "approved_cents": int(row["approved_cents"]),
        "exposure_cents": exposure,
        "exposure_usd": format_cents(exposure),
        "cost_entries": int(row["cost_entries"]),
        "beyond_max_age": age > max_age_days,
    }


def _bucket(items: list[Payload]) -> Payload:
    """The rollup figures shared by every grouping of the backlog."""
    estimated = sum(int(item["estimated_cents"]) for item in items)
    exposure = sum(int(item["exposure_cents"]) for item in items)
    return {
        "count": len(items),
        "estimated_cents": estimated,
        "actual_cents": sum(int(item["actual_cents"]) for item in items),
        "approved_cents": sum(int(item["approved_cents"]) for item in items),
        "exposure_cents": exposure,
        "exposure_usd": format_cents(exposure),
        "unpriced_count": sum(1 for item in items if not item["cost_entries"]),
        "overdue_count": sum(1 for item in items if item["overdue"]),
        "beyond_max_age_count": sum(1 for item in items if item["beyond_max_age"]),
        "oldest_age_days": max((int(i["age_days"]) for i in items), default=None),
        "oldest_code": items[0]["code"] if items else None,
    }


def _counts(items: list[Payload], key: str, order: tuple[str, ...]) -> dict[str, int]:
    counts = {value: 0 for value in order}
    for item in items:
        counts[str(item[key])] += 1
    return counts


def _rollup(items: list[Payload], key: str, order: tuple[str, ...]) -> list[Payload]:
    """One bucket per value of ``key``, in the declared order.

    ``items`` arrive oldest-first, so each bucket's first item is its
    oldest and ``oldest_code`` needs no second scan. Declared values
    with no work still get a zero bucket: a missing status row would
    read as "not measured" rather than "none waiting".
    """
    grouped: dict[str, list[Payload]] = {value: [] for value in order}
    for item in items:
        grouped[str(item[key])].append(item)
    return [{key: value, **_bucket(grouped[value])} for value in order]


def _by_place(items: list[Payload], key: str) -> list[Payload]:
    """Per-site / per-asset buckets, worst (oldest) first."""
    grouped: dict[str, list[Payload]] = {}
    for item in items:
        grouped.setdefault(str(item[key]), []).append(item)
    rows = []
    for value, group in grouped.items():
        row: Payload = {key: value, **_bucket(group)}
        if key == "site":
            row["asset_count"] = len({str(item["asset"]) for item in group})
        else:
            row["site"] = group[0]["site"]
        rows.append(row)
    rows.sort(key=lambda r: (-int(r["oldest_age_days"] or 0), -int(r["count"]), str(r[key])))
    return rows


def backlog_report(
    store: Store,
    *,
    as_of: date,
    site_code: str | None = None,
    max_age_days: int = DEFAULT_MAX_AGE_DAYS,
    oldest_limit: int = DEFAULT_OLDEST_LIMIT,
) -> Payload:
    """Open work orders aged as of ``as_of``; read-only, batched."""
    site_code = optional_code(site_code, "site")
    require_non_negative(max_age_days, "max_age_days")
    require_non_negative(oldest_limit, "oldest_limit")
    if site_code is not None:
        get_site_row(store, site_code)
    rows = store.fetch_all(_SQL, (site_code, site_code))
    items = [_item(row, as_of, max_age_days) for row in rows]
    # Oldest first; code breaks ties so the order is stable.
    items.sort(key=lambda i: (-int(i["age_days"]), str(i["code"])))
    ages = [int(item["age_days"]) for item in items]
    beyond = [item for item in items if item["beyond_max_age"]]
    bands = []
    for name, low, high in BANDS:
        group = [item for item in items if item["band"] == name]
        bands.append(
            {
                "band": name,
                "min_days": low,
                "max_days": high,
                **_bucket(group),
                "share_bp": ratio_bp(len(group), len(items)),
                "status_counts": _counts(group, "status", OPEN_STATUSES),
                "priority_counts": _counts(group, "priority", PRIORITIES),
            }
        )
    totals = _bucket(items)
    return {
        "as_of": as_of.isoformat(),
        "site": site_code,
        "max_age_days": max_age_days,
        "oldest_limit": oldest_limit,
        "open_count": len(items),
        "status_counts": _counts(items, "status", OPEN_STATUSES),
        "priority_counts": _counts(items, "priority", PRIORITIES),
        "kind_counts": _counts(items, "kind", WORK_KINDS),
        "estimated_cents": totals["estimated_cents"],
        "estimated_usd": format_cents(int(totals["estimated_cents"])),
        "actual_cents": totals["actual_cents"],
        "approved_cents": totals["approved_cents"],
        "exposure_cents": totals["exposure_cents"],
        "exposure_usd": totals["exposure_usd"],
        "unpriced_count": totals["unpriced_count"],
        "overdue_count": totals["overdue_count"],
        "unscheduled_count": sum(1 for i in items if i["age_basis"] == "created_at"),
        "future_dated_count": sum(1 for i in items if i["future_dated"]),
        "unassigned_count": sum(1 for i in items if not i["assigned_to"]),
        "requires_permit_count": sum(1 for i in items if i["requires_permit"]),
        "mean_age_days": mean_int(ages),
        "median_age_days": _median(ages),
        "oldest_age_days": totals["oldest_age_days"],
        "oldest_code": totals["oldest_code"],
        "beyond_max_age_count": len(beyond),
        "beyond_max_age": [str(item["code"]) for item in beyond],
        "attention_required": bool(beyond),
        "bands": bands,
        "by_status": _rollup(items, "status", OPEN_STATUSES),
        "by_priority": _rollup(items, "priority", PRIORITIES),
        "by_kind": _rollup(items, "kind", WORK_KINDS),
        "by_site": _by_place(items, "site"),
        "by_asset": _by_place(items, "asset"),
        "oldest_items": items[:oldest_limit],
        "items": items,
    }
