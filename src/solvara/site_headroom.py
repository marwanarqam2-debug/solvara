"""Read-only site grid headroom report.

Deepens ``site capacity`` (one site, rated watts by asset kind/status)
into the fleet question: which sites are over, or nearly over, their
grid export limit, and what pipeline sits behind them? Not ``grid
headroom`` either: that judges operating rated power against the
*effective* agreement ceiling at one instant; this judges it against
each site's static ``grid_limit_w`` fleet-wide, with no time dimension.

Definitions follow ``sites.site_capacity`` so the commands cannot
disagree: operating = assets in ``operating``; installed excludes
``planned``/``decommissioned``. Pipeline = planned plus installed-but-
not-operating (``installed``/``maintenance``/``faulted``/``curtailed``);
projection = operating + pipeline. A zero limit means none recorded:
headroom/utilisation are ``None``, the site is flagged, and it never
fails alone. Fleet headroom sums limited sites only, with gross excess
and gross positive headroom beside the net (netting hides an over-limit
site behind a roomy neighbour). Failing = over limit, or headroom
strictly below ``--warn-bp`` (exactly at the band passes; exactly at
the limit fails any positive band). A pipeline that would exceed is
listed, not failing. Two batched queries feed everything.
"""

from __future__ import annotations

from solvara import validate
from solvara.assets import ASSET_KINDS, ASSET_STATUSES
from solvara.errors import NotFoundError, ValidationError
from solvara.render import Payload
from solvara.sites import SITE_KINDS, SITE_STATUSES
from solvara.store import Row, Store
from solvara.units import format_bp, format_kw, mean_int, median_int, ratio_bp, require_bp

DEFAULT_WARN_BP = 1000
_INSTALLED_NOT_OPERATING = ("installed", "maintenance", "faulted", "curtailed")
_BANDS = ("over_limit", "0_1000", "1000_2500", "2500_5000", "5000_plus", "no_grid_limit")


def _band(headroom_bp: int | None) -> str:
    if headroom_bp is None:
        return "no_grid_limit"
    limits = ((0, "over_limit"), (1000, "0_1000"), (2500, "1000_2500"), (5000, "2500_5000"))
    return next((name for limit, name in limits if headroom_bp < limit), "5000_plus")


def _kw(watts: int | None) -> str | None:
    return format_kw(watts) if watts is not None else None


def _site_entry(site: Row, groups: list[Row], warn_bp: int) -> Payload:
    by_status: dict[str, Payload] = {
        status: {"assets": 0, "rated_w": 0, "capacity_wh": 0} for status in ASSET_STATUSES
    }
    by_kind: dict[str, Payload] = {
        kind: {"assets": 0, "rated_w": 0, "operating_w": 0, "planned_w": 0, "pipeline_w": 0}
        for kind in ASSET_KINDS
    }
    for row in groups:
        count, watts = int(row["n"]), int(row["watts"] or 0)
        status, kind = str(row["status"]), str(row["kind"])
        for bucket, key, amount in (
            (by_status[status], "assets", count),
            (by_status[status], "rated_w", watts),
            (by_status[status], "capacity_wh", int(row["wh"] or 0)),
            (by_kind[kind], "assets", count),
            (by_kind[kind], "rated_w", watts),
            (by_kind[kind], "operating_w", watts if status == "operating" else 0),
            (by_kind[kind], "planned_w", watts if status == "planned" else 0),
            (
                by_kind[kind],
                "pipeline_w",
                watts if status == "planned" or status in _INSTALLED_NOT_OPERATING else 0,
            ),
        ):
            bucket[key] = int(bucket[key]) + amount

    def watts_of(*statuses: str) -> int:
        return sum(int(by_status[status]["rated_w"]) for status in statuses)

    def count_of(*statuses: str) -> int:
        return sum(int(by_status[status]["assets"]) for status in statuses)

    limit_w = int(site["grid_limit_w"])
    if limit_w < 0:  # pragma: no cover - schema CHECK prevents this
        raise ValidationError("grid limit is negative", code="negative_value")
    operating_w = watts_of("operating")
    planned_w = watts_of("planned")
    installed_not_operating_w = watts_of(*_INSTALLED_NOT_OPERATING)
    installed_w = operating_w + installed_not_operating_w
    pipeline_w = planned_w + installed_not_operating_w
    projected_w = operating_w + pipeline_w
    limited = limit_w > 0
    headroom_w = limit_w - operating_w if limited else None
    pipeline_headroom_w = limit_w - projected_w if limited else None
    headroom_bp = ratio_bp(headroom_w, limit_w) if headroom_w is not None else None
    pipeline_headroom_bp = ratio_bp(pipeline_headroom_w or 0, limit_w) if limited else None
    over = limited and operating_w > limit_w
    below_warn = headroom_bp is not None and headroom_bp < warn_bp
    near = below_warn and not over
    pipeline_exceed = limited and projected_w > limit_w
    pipeline_below_warn = pipeline_headroom_bp is not None and pipeline_headroom_bp < warn_bp
    state = "over_limit" if over else "near_limit" if near else "ok" if limited else "no_grid_limit"
    flags = [
        name
        for name, hit in (
            ("over_limit", over),
            ("near_limit", near),
            ("no_grid_limit", not limited),
            ("pipeline_would_exceed", pipeline_exceed),
            ("pipeline_below_warn", pipeline_below_warn and not pipeline_exceed),
            ("no_operating_assets", count_of("operating") == 0),
        )
        if hit
    ]
    return {
        "site": site["code"],
        "name": site["name"],
        "kind": site["kind"],
        "status": site["status"],
        "grid_limit_w": limit_w,
        "grid_limit_kw": _kw(limit_w),
        "operating_rated_w": operating_w,
        "operating_rated_kw": _kw(operating_w),
        "installed_rated_w": installed_w,
        "installed_rated_kw": _kw(installed_w),
        "planned_rated_w": planned_w,
        "planned_rated_kw": _kw(planned_w),
        "installed_not_operating_w": installed_not_operating_w,
        "pipeline_rated_w": pipeline_w,
        "pipeline_rated_kw": _kw(pipeline_w),
        "projected_rated_w": projected_w,
        "projected_rated_kw": _kw(projected_w),
        "decommissioned_rated_w": watts_of("decommissioned"),
        "total_rated_w": watts_of(*ASSET_STATUSES),
        "headroom_w": headroom_w,
        "headroom_kw": _kw(headroom_w),
        "headroom_bp": headroom_bp,
        "headroom_percent": format_bp(headroom_bp),
        "utilisation_bp": ratio_bp(operating_w, limit_w) if limited else None,
        "excess_w": operating_w - limit_w if over else 0,
        "pipeline_headroom_w": pipeline_headroom_w,
        "pipeline_headroom_kw": _kw(pipeline_headroom_w),
        "pipeline_headroom_bp": pipeline_headroom_bp,
        "projected_utilisation_bp": ratio_bp(projected_w, limit_w) if limited else None,
        "state": state,
        "band": _band(headroom_bp),
        "over_limit": over,
        "near_limit": near,
        "below_warn_headroom": below_warn,
        "no_grid_limit": not limited,
        "pipeline_would_exceed": pipeline_exceed,
        "pipeline_below_warn": pipeline_below_warn,
        "assets": count_of(*ASSET_STATUSES),
        "operating_assets": count_of("operating"),
        "planned_assets": count_of("planned"),
        "pipeline_assets": count_of("planned", *_INSTALLED_NOT_OPERATING),
        "operating_capacity_wh": int(by_status["operating"]["capacity_wh"]),
        "planned_capacity_wh": int(by_status["planned"]["capacity_wh"]),
        "by_asset_status": by_status,
        "by_asset_kind": by_kind,
        "flags": flags,
        "attention_required": below_warn,
    }


def _subtotal(entries: list[Payload]) -> Payload:
    """Fleet/group totals; headroom nets limited sites only, with the
    gross excess and gross positive headroom beside it."""
    limited = [entry for entry in entries if not entry["no_grid_limit"]]

    def total(key: str, rows: list[Payload] = entries) -> int:
        return sum(int(row[key]) for row in rows)

    limit_w = total("grid_limit_w", limited)
    limited_operating_w = total("operating_rated_w", limited)
    headroom_w = limit_w - limited_operating_w
    projected_w = total("projected_rated_w", limited)
    headroom_bps = [int(entry["headroom_bp"]) for entry in limited]
    return {
        "sites": len(entries),
        "limited_sites": len(limited),
        "no_grid_limit_sites": len(entries) - len(limited),
        "grid_limit_w": limit_w,
        "grid_limit_kw": _kw(limit_w),
        "operating_rated_w": total("operating_rated_w"),
        "operating_rated_kw": _kw(total("operating_rated_w")),
        "limited_operating_rated_w": limited_operating_w,
        "installed_rated_w": total("installed_rated_w"),
        "planned_rated_w": total("planned_rated_w"),
        "pipeline_rated_w": total("pipeline_rated_w"),
        "pipeline_rated_kw": _kw(total("pipeline_rated_w")),
        "projected_rated_w": total("projected_rated_w"),
        "headroom_w": headroom_w if limited else None,
        "headroom_kw": _kw(headroom_w) if limited else None,
        "headroom_bp": ratio_bp(headroom_w, limit_w) if limited else None,
        "utilisation_bp": ratio_bp(limited_operating_w, limit_w) if limited else None,
        "gross_excess_w": total("excess_w"),
        "gross_positive_headroom_w": sum(max(0, int(e["headroom_w"])) for e in limited),
        "pipeline_headroom_w": limit_w - projected_w if limited else None,
        "pipeline_headroom_bp": ratio_bp(limit_w - projected_w, limit_w) if limited else None,
        "over_limit_sites": sum(1 for e in entries if e["over_limit"]),
        "near_limit_sites": sum(1 for e in entries if e["near_limit"]),
        "pipeline_exceed_sites": sum(1 for entry in entries if entry["pipeline_would_exceed"]),
        "assets": total("assets"),
        "operating_assets": total("operating_assets"),
        "planned_assets": total("planned_assets"),
        "mean_headroom_bp": mean_int(headroom_bps),
        "median_headroom_bp": median_int(headroom_bps),
        "min_headroom_bp": min(headroom_bps) if headroom_bps else None,
        "max_headroom_bp": max(headroom_bps) if headroom_bps else None,
    }


def headroom_report(
    store: Store, *, site_code: str | None = None, warn_bp: int = DEFAULT_WARN_BP
) -> Payload:
    """Grid headroom snapshot; an unknown ``site_code`` errors, never
    an empty report, and unscoped every site appears, tightest first."""
    warn_bp = require_bp(
        warn_bp, "warn_bp", code="bad_threshold", message="warn_bp must be 0..10000 bp"
    )
    site_code = validate.optional_code(site_code, "site")
    site_rows = store.fetch_all(
        "SELECT * FROM sites WHERE (? IS NULL OR code = ?) ORDER BY code", (site_code, site_code)
    )
    if site_code is not None and not site_rows:
        raise NotFoundError(f"site not found: {site_code}", code="site_not_found")
    group_rows = store.fetch_all(
        "SELECT assets.site_id AS site_id, assets.kind AS kind, assets.status AS status,"
        " COUNT(*) AS n, SUM(assets.rated_power_w) AS watts,"
        " SUM(assets.capacity_wh) AS wh FROM assets"
        " JOIN sites ON sites.id = assets.site_id"
        " WHERE (? IS NULL OR sites.code = ?)"
        " GROUP BY assets.site_id, assets.kind, assets.status",
        (site_code, site_code),
    )
    groups: dict[int, list[Row]] = {}
    for row in group_rows:
        groups.setdefault(int(row["site_id"]), []).append(row)
    entries = [_site_entry(site, groups.get(int(site["id"]), []), warn_bp) for site in site_rows]
    entries.sort(
        key=lambda entry: (
            entry["headroom_bp"] is None,
            int(entry["headroom_bp"]) if entry["headroom_bp"] is not None else 0,
            str(entry["site"]),
        )
    )

    def codes(key: str) -> list[str]:
        return [str(entry["site"]) for entry in entries if entry[key]]

    limited = [entry for entry in entries if entry["headroom_bp"] is not None]
    tightest = limited[0] if limited else None
    loosest = limited[-1] if limited else None
    attention = any(entry["attention_required"] for entry in entries)
    rollup = _subtotal(entries)
    rollup.update(
        {
            "bands": {
                band: sum(1 for entry in entries if entry["band"] == band) for band in _BANDS
            },
            "tightest_site": (
                {
                    "site": tightest["site"],
                    "headroom_bp": tightest["headroom_bp"],
                    "headroom_w": tightest["headroom_w"],
                }
                if tightest
                else None
            ),
            "loosest_site": (
                {
                    "site": loosest["site"],
                    "headroom_bp": loosest["headroom_bp"],
                    "headroom_w": loosest["headroom_w"],
                }
                if loosest
                else None
            ),
            "attention_required": attention,
        }
    )
    return {
        "site": site_code,
        "warn_bp": warn_bp,
        "warn_percent": format_bp(warn_bp),
        "rules": {
            "limit": "static sites.grid_limit_w, not the effective agreement ceiling",
            "operating": "assets in operating status (site capacity definition)",
            "installed": "assets neither planned nor decommissioned",
            "pipeline": "planned plus installed/maintenance/faulted/curtailed assets",
            "projected": "operating plus pipeline (all non-decommissioned at once)",
            "zero_limit": "no recorded limit; headroom undefined, never fails alone",
            "fails_on": "over limit, or headroom_bp strictly below warn_bp",
            "pipeline_exceed": "listed only; a projection over the limit does not fail",
            "fleet_headroom": "limited sites only; gross excess shown beside the net",
            "order": "tightest headroom_bp first, no-limit sites last, then site code",
        },
        "sites": entries,
        "over_limit_sites": codes("over_limit"),
        "near_limit_sites": codes("near_limit"),
        "attention_sites": codes("attention_required"),
        "no_grid_limit_sites": codes("no_grid_limit"),
        "pipeline_exceed_sites": codes("pipeline_would_exceed"),
        "by_site_status": {
            s: _subtotal([e for e in entries if e["status"] == s]) for s in SITE_STATUSES
        },
        "by_site_kind": {k: _subtotal([e for e in entries if e["kind"] == k]) for k in SITE_KINDS},
        "rollup": rollup,
        "attention_required": attention,
    }
