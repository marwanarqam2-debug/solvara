"""Battery fleet health report assembly: scope, rollups, chase lists.

The per-battery estimate and its caveats live in
``solvara.battery_health``; this module runs the three batched
queries (sites, batteries, dispatch plans), scopes them to one
site when asked, and rolls the battery rows up by SoH band and by
site (empty sites included, as in ``asset age``).
"""

from __future__ import annotations

from collections import defaultdict

from solvara import validate
from solvara.assets import ASSET_STATUSES
from solvara.battery_health import (
    BAND_ORDER,
    DEFAULT_DEEP_DISCHARGE_BP,
    DEFAULT_IDLE_DAYS,
    DEFAULT_MIN_SOH_BP,
    MIN_SOC_SWING_BP,
    battery_item,
    pick,
    summarise,
)
from solvara.errors import NotFoundError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import ratio_bp, require_bp, require_non_negative, require_threshold_bp


def health_report(
    store: Store,
    *,
    as_of: str,
    site_code: str | None = None,
    min_soh_bp: int = DEFAULT_MIN_SOH_BP,
    idle_days: int = DEFAULT_IDLE_DAYS,
    deep_discharge_bp: int = DEFAULT_DEEP_DISCHARGE_BP,
) -> Payload:
    """Snapshot; unknown ``--site`` errors, empty sites still roll up."""
    day = parse_day(as_of, "as_of")
    min_soh_bp = require_threshold_bp(min_soh_bp, "min_soh_bp")
    idle_days = require_non_negative(idle_days, "idle_days")
    deep_discharge_bp = require_bp(deep_discharge_bp, "deep_discharge_bp")
    site_code = validate.optional_code(site_code, "site")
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
        "SELECT dispatch_plans.* FROM dispatch_plans JOIN assets"
        " ON assets.id = dispatch_plans.asset_id JOIN sites"
        " ON sites.id = assets.site_id WHERE assets.kind = 'battery'"
        " AND (? IS NULL OR sites.code = ?)"
        " ORDER BY dispatch_plans.ends_at, dispatch_plans.id",
        (site_code, site_code),
    )
    plans: dict[int, list[Row]] = defaultdict(list)
    for plan in plan_rows:
        plans[int(plan["asset_id"])].append(plan)
    items = [
        battery_item(r, plans[int(r["id"])], day, min_soh_bp, idle_days, deep_discharge_bp)
        for r in battery_rows
    ]
    bands = [
        {
            "band": band,
            **summarise(own := [i for i in items if i["soh_band"] == band]),
            "assets": [i["asset"] for i in own],
        }
        for band in BAND_ORDER
    ]
    sites = [
        {
            "site": str(r["code"]),
            "site_kind": r["kind"],
            "site_status": r["status"],
            **summarise([i for i in items if i["site"] == r["code"]]),
            "below_assets": [
                i["asset"] for i in items if i["site"] == r["code"] and i["below_min_soh"]
            ],
        }
        for r in site_rows
    ]
    below = sorted(
        (i for i in items if i["below_min_soh"]), key=lambda i: (int(i["soh_bp"]), str(i["asset"]))
    )
    known = [i for i in items if i["soh_bp"] is not None]
    rollup: Payload = {
        **summarise(items),
        "known_soh_bp": ratio_bp(len(known), len(items)),
        "worst_battery": min(known, key=lambda i: (int(i["soh_bp"]), str(i["asset"])))["asset"]
        if known
        else None,
        "by_status": {s: sum(1 for i in items if i["status"] == s) for s in ASSET_STATUSES},
        "sites": len(sites),
        "sites_with_below_min_soh": sum(1 for s in sites if s["below_min_soh"]),
        "attention_required": bool(below),
    }
    idle_rows = sorted(
        (i for i in items if i["idle"] or i["never_dispatched"]),
        key=lambda i: (-(int(i["days_since_last_dispatch"] or 0)), str(i["asset"])),
    )
    return {
        "as_of": day.isoformat(),
        "site": site_code,
        "min_soh_bp": min_soh_bp,
        "idle_days": idle_days,
        "deep_discharge_bp": deep_discharge_bp,
        "rules": {
            "soh_basis": "estimated, not measured: no capacity test is stored; per"
            " completed plan implied capacity = |stored Wh| / |final-initial SoC|, SoH ="
            " implied / nameplate, headline is the median of usable plans",
            "soh_caveat": "inherits each plan's efficiency assumption and SoC reporting"
            " error; reported unclamped, above 100% is flagged",
            "usable_plan": f"completed, window ended by as-of, SoC swing at least"
            f" {MIN_SOC_SWING_BP}bp in the stored-energy direction; smaller or"
            " wrong-signed swings are unusable, never averaged",
            "unknown_soh": "no usable plan: counted and chased, never failed",
            "idle": "operating/curtailed with no completed dispatch ending within"
            " idle_days (exactly at the allowance passes)",
            "deep_discharge": "completed discharge ending at or below deep_discharge_bp",
            "equivalent_cycles": "discharged stored Wh over nameplate, as in battery soc",
            "snapshot": "current asset/plan status; history is not reconstructed",
            "fails_on": "known estimated SoH below min_soh_bp (exactly at it passes)",
        },
        "batteries": items,
        "by_band": bands,
        "sites": sites,
        "below_min_soh": pick(
            below,
            "asset site status nameplate_kwh soh_bp soh" " soh_samples latest_soh_bp age_days",
        ),
        "idle": pick(
            idle_rows,
            "asset site status nameplate_kwh soh_bp"
            " last_dispatch_ends_at days_since_last_dispatch never_dispatched",
        ),
        "deep_discharge": pick(
            [i for i in items if i["deep_discharge_events"]],
            "asset site status deep_discharge_events deepest_soc_bp" " last_deep_discharge_plan",
        ),
        "unknown_soh": pick(
            [i for i in items if i["soh_bp"] is None],
            "asset site status nameplate_kwh completed_plans unusable_plans"
            " scheduled_plans never_dispatched",
        ),
        "rollup": rollup,
        "compliant": not below,
        "attention_required": bool(below),
    }
