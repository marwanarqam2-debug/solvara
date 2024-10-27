"""Battery dispatch-plan adherence report assembly.

Scope, window and rollups around ``solvara.battery_adherence``:
three batched queries (sites, batteries, plans starting in the
inclusive date window) feed the per-plan rows, per-battery and
per-site rollups (empty sites and plan-less batteries included, as
in ``battery health``), the direction split and the chase lists.
A plan is attributed to the window by its scheduled start, so a
window straddling midnight counts once, in the period it was due
to begin; status is the current snapshot, never reconstructed.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

from solvara import validate
from solvara.battery_adherence import (
    DEFAULT_MIN_ADHERENCE_BP,
    DEFAULT_TOLERANCE_BP,
    DIRECTIONS,
    battery_item,
    pick,
    plan_item,
    summarise,
)
from solvara.errors import NotFoundError, ValidationError
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import day_start, format_instant, parse_day
from solvara.units import require_bp, require_threshold_bp

_PLAN_KEYS = (
    "code asset site direction status starts_at ends_at initial_soc_bp"
    " projected_soc_bp final_soc_bp variance_bp planned_stored_wh"
    " actual_stored_wh variance_wh abs_variance_wh classification"
    " adherence_bp"
)
_BATTERY_KEYS = (
    "asset site status capacity_kwh due_plans completed_plans"
    " scheduled_plans completion_rate_bp adherence_bp on_target_rate_bp"
    " abs_variance_wh max_abs_variance_bp flags"
)


def _window_stamps(start: date, end: date) -> tuple[str, str]:
    """Half-open stamps for the inclusive date window [start, end]."""
    lower = format_instant(day_start(start))
    if end == date.max:
        # No representable day after the last one; the T24 bound
        # sorts after every stamp of that day and is never parsed.
        return lower, "9999-12-31T24:00:00Z"
    return lower, format_instant(day_start(end + timedelta(days=1)))


def adherence_report(
    store: Store,
    *,
    from_on: str,
    to_on: str,
    site_code: str | None = None,
    min_adherence_bp: int = DEFAULT_MIN_ADHERENCE_BP,
    tolerance_bp: int = DEFAULT_TOLERANCE_BP,
) -> Payload:
    """Snapshot; unknown ``--site`` errors, empty scope still rolls up."""
    start = parse_day(from_on, "from")
    end = parse_day(to_on, "to")
    if end < start:
        raise ValidationError("to must not be before from", code="bad_period")
    min_adherence_bp = require_threshold_bp(min_adherence_bp, "min_adherence_bp")
    tolerance_bp = require_bp(tolerance_bp, "tolerance_bp")
    site_code = validate.optional_code(site_code, "site")
    lower, upper = _window_stamps(start, end)
    site_rows = store.fetch_all(
        "SELECT code, kind, status FROM sites WHERE (? IS NULL OR code = ?) ORDER BY code",
        (site_code, site_code),
    )
    if site_code is not None and not site_rows:
        raise NotFoundError(f"site not found: {site_code}", code="site_not_found")
    battery_rows = store.fetch_all(
        "SELECT assets.*, sites.code AS site_code FROM assets JOIN sites"
        " ON sites.id = assets.site_id WHERE assets.kind = 'battery'"
        " AND (? IS NULL OR sites.code = ?) ORDER BY sites.code, assets.code",
        (site_code, site_code),
    )
    plan_rows = store.fetch_all(
        "SELECT dispatch_plans.*, assets.code AS asset_code,"
        " assets.capacity_wh AS capacity_wh, sites.code AS site_code"
        " FROM dispatch_plans JOIN assets ON assets.id = dispatch_plans.asset_id"
        " JOIN sites ON sites.id = assets.site_id"
        " WHERE assets.kind = 'battery' AND (? IS NULL OR sites.code = ?)"
        " AND dispatch_plans.starts_at >= ? AND dispatch_plans.starts_at < ?"
        " ORDER BY dispatch_plans.starts_at, dispatch_plans.code",
        (site_code, site_code, lower, upper),
    )
    plans = [plan_item(row, tolerance_bp) for row in plan_rows]
    by_asset: dict[str, list[Payload]] = defaultdict(list)
    by_site: dict[str, list[Payload]] = defaultdict(list)
    for plan in plans:
        by_asset[str(plan["asset"])].append(plan)
        by_site[str(plan["site"])].append(plan)
    batteries = [
        battery_item(row, by_asset[str(row["code"])], min_adherence_bp) for row in battery_rows
    ]
    sites = [
        {
            "site": str(row["code"]),
            "site_kind": row["kind"],
            "site_status": row["status"],
            "batteries": sum(1 for b in batteries if b["site"] == row["code"]),
            **summarise(by_site[str(row["code"])], min_adherence_bp),
            "below_assets": [
                b["asset"]
                for b in batteries
                if b["site"] == row["code"] and b["attention_required"]
            ],
            "assets": [b["asset"] for b in batteries if b["site"] == row["code"]],
        }
        for row in site_rows
    ]
    by_direction = [
        {
            "direction": direction,
            **summarise([p for p in plans if p["direction"] == direction], min_adherence_bp),
        }
        for direction in DIRECTIONS
    ]
    below = [b for b in batteries if b["attention_required"]]
    known = [b for b in batteries if b["adherence_bp"] is not None]
    worst = min(known, key=lambda b: (int(b["adherence_bp"]), str(b["asset"])), default=None)
    fleet = summarise(plans, min_adherence_bp)
    rollup: Payload = {
        **fleet,
        "batteries": len(batteries),
        "sites": len(sites),
        "batteries_assessed": sum(1 for b in batteries if b["assessed"]),
        "batteries_below_threshold": len(below),
        "sites_below_threshold": sum(1 for s in sites if s["attention_required"]),
        "worst_battery": worst["asset"] if worst else None,
        "worst_battery_adherence_bp": worst["adherence_bp"] if worst else None,
        # The gate is per battery (as health gates per battery);
        # the fleet aggregate is reported, not allowed to dilute.
        "attention_required": bool(below),
    }
    off_target = sorted(
        (p for p in plans if p["on_target"] is False),
        key=lambda p: (-int(p["abs_variance_bp"]), str(p["code"])),
    )
    return {
        "from": start.isoformat(),
        "to": end.isoformat(),
        "site": site_code,
        "min_adherence_bp": min_adherence_bp,
        "tolerance_bp": tolerance_bp,
        "rules": {
            "window": "inclusive dates; a plan counts in the window its"
            " scheduled start falls in, whatever its end or completion time",
            "actual_stored_wh": "inferred, not metered: (final-initial SoC bp)"
            " x nameplate capacity / 10000, half-up per plan; inherits SoC"
            " reporting error and nameplate fade (see battery health)",
            "variance_wh": "actual minus planned stored Wh, summed as stored;"
            " variance_bp is final minus projected SoC, so the two differ by"
            " the projection's rounding",
            "adherence_bp": "energy-weighted over completed plans:"
            " 10000 - sum|variance Wh|/sum|planned stored Wh|, floored at 0"
            " with error_bp unclamped beside it",
            "on_target": f"completed with |final-projected SoC| at most"
            f" {tolerance_bp}bp; beyond it, direction decides under- versus"
            " over-delivery",
            "completion_rate_bp": "completed over due (completed + scheduled);"
            " cancelled plans are withdrawn, rated separately, never due",
            "scheduled": "still-scheduled plans count uncompleted; run the"
            " report over an elapsed period for a settled reading",
            "unknown": "no due plan: adherence and completion are null,"
            " counted and chased, never failed",
            "snapshot": "current asset/plan status; history is not reconstructed",
            "fails_on": "a battery with known adherence or completion below"
            " min_adherence_bp (exactly at it passes); the fleet aggregate"
            " cannot dilute a failing battery",
        },
        "plans": plans,
        "batteries": batteries,
        "sites": sites,
        "by_direction": by_direction,
        "off_target": pick(off_target, _PLAN_KEYS),
        "uncompleted": pick([p for p in plans if p["status"] == "scheduled"], _PLAN_KEYS),
        "cancelled": pick([p for p in plans if p["status"] == "cancelled"], _PLAN_KEYS),
        "wrong_signed": pick([p for p in plans if p["wrong_signed"]], _PLAN_KEYS),
        "below_threshold": pick(below, _BATTERY_KEYS),
        "no_due_plans": pick([b for b in batteries if not b["assessed"]], _BATTERY_KEYS),
        "rollup": rollup,
        "compliant": not below,
        "attention_required": bool(below),
    }
