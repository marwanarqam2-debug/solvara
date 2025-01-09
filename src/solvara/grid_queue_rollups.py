"""Stage, age-band and per-site rollups for the grid queue report.

Split from ``grid_queue`` at the aggregation seam: that module owns
the snapshot query and per-application ageing/staleness, this one
owns how applications fold into stage/band rows and how each site's
queued export judges against its static grid headroom.
"""

from __future__ import annotations

from solvara.interconnect_requests import LIVE_STATUSES, REQUEST_STATUSES
from solvara.render import Payload
from solvara.store import Row
from solvara.units import format_kw, mean_int, median_int, ratio_bp

BANDS = ("future", "0_90", "91_180", "181_365", "366_730", "731_plus")
TERMINAL = ("connected", "withdrawn", "rejected")


def kw(watts: int | None) -> str | None:
    return format_kw(watts) if watts is not None else None


def age_list(items: list[Payload]) -> list[int]:
    return [int(item["age_days"]) for item in items if int(item["age_days"]) >= 0]


def total(items: list[Payload], key: str) -> int:
    return sum(int(item[key]) for item in items)


def group(items: list[Payload], key: str, names: tuple[str, ...]) -> list[Payload]:
    total_export = sum(int(item["export_w"]) for item in items)
    rows = []
    for name in names:
        group = [item for item in items if item[key] == name]
        ages = age_list(group) if name in LIVE_STATUSES or key != "stage" else []
        export_w = sum(int(item["export_w"]) for item in group)
        rows.append(
            {
                key: name,
                "applications": len(group),
                "capacity_w": sum(int(item["capacity_w"]) for item in group),
                "capacity_kw": kw(sum(int(item["capacity_w"]) for item in group)),
                "export_w": export_w,
                "export_kw": kw(export_w),
                "export_share_bp": ratio_bp(export_w, total_export),
                "stale": sum(1 for item in group if item["stale"]),
                "future_dated": sum(1 for item in group if item["future_dated"]),
                "mean_age_days": mean_int(ages),
                "median_age_days": median_int(ages),
                "max_age_days": max(ages) if ages else None,
            }
        )
    return rows


def site_entry(site: Row, items: list[Payload]) -> Payload:
    limit_w = int(site["grid_limit_w"])
    operating_w = int(site["operating_w"] or 0)
    limited = limit_w > 0
    headroom_w = limit_w - operating_w if limited else None
    queued = [item for item in items if item["queued"]]
    draft = [item for item in items if item["stage"] == "draft"]
    live = [item for item in items if item["live"]]
    queued_export_w = sum(int(item["export_w"]) for item in queued)
    shortfall_w = max(0, queued_export_w - headroom_w) if headroom_w is not None else None
    ages = age_list(live)
    flags = [
        name
        for name, hit in (
            ("no_grid_limit", not limited),
            ("queued_exceeds_headroom", bool(shortfall_w)),
            ("over_limit", limited and operating_w > limit_w),
            ("stale_applications", any(item["stale"] for item in items)),
            ("future_dated", any(item["future_dated"] for item in items)),
        )
        if hit
    ]
    return {
        "site": site["code"],
        "name": site["name"],
        "kind": site["kind"],
        "status": site["status"],
        "grid_limit_w": limit_w,
        "grid_limit_kw": kw(limit_w),
        "operating_rated_w": operating_w,
        "operating_rated_kw": kw(operating_w),
        "headroom_w": headroom_w,
        "headroom_kw": kw(headroom_w),
        "headroom_bp": ratio_bp(headroom_w, limit_w) if headroom_w is not None else None,
        "applications": len(items),
        "live_applications": len(live),
        "queued_applications": len(queued),
        "draft_applications": len(draft),
        "terminal_applications": sum(1 for item in items if item["stage"] in TERMINAL),
        "queued_capacity_w": sum(int(item["capacity_w"]) for item in queued),
        "queued_export_w": queued_export_w,
        "queued_export_kw": kw(queued_export_w),
        "draft_export_w": sum(int(item["export_w"]) for item in draft),
        "live_export_w": sum(int(item["export_w"]) for item in live),
        "queued_share_of_headroom_bp": (
            ratio_bp(queued_export_w, headroom_w)
            if headroom_w is not None and headroom_w > 0
            else None
        ),
        "headroom_after_queue_w": (
            headroom_w - queued_export_w if headroom_w is not None else None
        ),
        "shortfall_w": shortfall_w,
        "shortfall_kw": kw(shortfall_w),
        "queued_fits_headroom": shortfall_w == 0 if shortfall_w is not None else None,
        "stale": sum(1 for item in items if item["stale"]),
        "stale_export_w": sum(int(item["export_w"]) for item in items if item["stale"]),
        "future_dated": sum(1 for item in items if item["future_dated"]),
        "mean_age_days": mean_int(ages),
        "max_age_days": max(ages) if ages else None,
        "oldest_application": (
            max(live, key=lambda i: int(i["age_days"]))["request"] if ages else None
        ),
        "by_stage": {
            stage: sum(1 for item in items if item["stage"] == stage) for stage in REQUEST_STATUSES
        },
        "flags": flags,
    }
