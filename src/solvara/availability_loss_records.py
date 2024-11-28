"""Record loading for availability loss attribution.

The five batched queries behind ``availability_loss``: sites/assets,
outages, curtailments, and the fault / maintenance-work context
counts. Loaders classify each record into its attribution category,
clip it to the window, and seed the gross (standalone) claim;
``run_sweep`` validates inputs, loads, and sweeps every site.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from solvara import validate
from solvara.availability_loss import (
    CATEGORIES,
    Event,
    Sweep,
    category,
    clip,
    seconds,
    sweep_site,
)
from solvara.outage_reliability import parse_bound
from solvara.sites import site_filter_params
from solvara.store import Store
from solvara.timeutil import parse_instant, window_stamps
from solvara.units import optional_bp

_SITES_SQL = (
    "SELECT s.code AS site, s.status AS site_status, a.code AS asset, a.kind,"
    " a.status AS asset_status, a.rated_power_w FROM sites s"
    " LEFT JOIN assets a ON a.site_id = s.id WHERE (? IS NULL OR s.code = ?)"
    " ORDER BY s.code, a.code"
)
_OUTAGES_SQL = (
    "SELECT o.code, o.starts_at, o.ends_at, o.cause, o.planned, a.code AS asset,"
    " a.kind, a.rated_power_w, s.code AS site FROM outages o"
    " JOIN assets a ON a.id = o.asset_id JOIN sites s ON s.id = a.site_id"
    " WHERE (? IS NULL OR s.code = ?) AND o.starts_at < ?"
    " AND (? < o.ends_at OR o.ends_at IS NULL) ORDER BY s.code, o.starts_at, o.code"
)
_CURTAIL_SQL = (
    "SELECT c.code, c.starts_at, c.ends_at, c.limit_w, c.status, s.code AS site"
    " FROM curtailments c JOIN sites s ON s.id = c.site_id"
    " WHERE (? IS NULL OR s.code = ?) AND c.starts_at < ? AND c.ends_at > ?"
    " ORDER BY s.code, c.starts_at, c.code"
)
_FAULTS_SQL = (
    "SELECT s.code AS site, f.severity, f.resolved_at FROM faults f"
    " JOIN assets a ON a.id = f.asset_id JOIN sites s ON s.id = a.site_id"
    " WHERE (? IS NULL OR s.code = ?) AND a.status NOT IN ('planned', 'decommissioned')"
    " AND f.detected_at < ? AND (? < f.resolved_at OR f.resolved_at IS NULL)"
)
_WORK_SQL = (
    "SELECT s.code AS site, w.kind, w.scheduled_start, w.scheduled_end"
    " FROM work_orders w JOIN assets a ON a.id = w.asset_id"
    " JOIN sites s ON s.id = a.site_id WHERE (? IS NULL OR s.code = ?)"
    " AND a.status NOT IN ('planned', 'decommissioned')"
    " AND w.kind IN ('preventive', 'corrective') AND w.status != 'cancelled'"
    " AND w.scheduled_start IS NOT NULL AND w.scheduled_end IS NOT NULL"
    " AND w.scheduled_start < ? AND w.scheduled_end > ?"
)


def _load_sites(sweep: Sweep, rows: list[dict[str, Any]]) -> None:
    for row in rows:
        site = sweep.sites.setdefault(
            str(row["site"]), {"status": row["site_status"], "assets": {}}
        )
        if row["asset"] and row["asset_status"] not in ("planned", "decommissioned"):
            site["assets"][str(row["asset"])] = {
                "kind": str(row["kind"]),
                "rated_w": int(row["rated_power_w"]),
            }
    for code, site in sweep.sites.items():
        site["rated_w"] = sum(a["rated_w"] for a in site["assets"].values())
        site["potential_ws"] = site["rated_w"] * sweep.window_seconds
        sweep.by_site[code] = defaultdict(int)
        sweep.context[code] = defaultdict(int)


def _load_outages(sweep: Sweep, rows: list[dict[str, Any]]) -> dict[str, list[Event]]:
    by_site: dict[str, list[Event]] = defaultdict(list)
    for row in rows:
        site = sweep.sites[str(row["site"])]
        if str(row["asset"]) not in site["assets"]:
            sweep.excluded_outages += 1
            continue
        planned = bool(row["planned"])
        cause = category(str(row["cause"]), planned)
        clipped = clip(str(row["starts_at"]), row["ends_at"], sweep.start, sweep.end)
        event: Event = {
            "source": "outage",
            "code": str(row["code"]),
            "site": str(row["site"]),
            "asset": str(row["asset"]),
            "kind": str(row["kind"]),
            "cause": cause,
            "record_cause": str(row["cause"]),
            "planned": planned,
            "open": row["ends_at"] is None,
            "clipped": clipped,
            "rated_w": int(row["rated_power_w"]),
            "limit_w": None,
            "gross_ws": int(row["rated_power_w"]) * seconds(clipped),
            "bucket": defaultdict(int),
        }
        sweep.events.append(event)
        by_site[event["site"]].append(event)
        for bucket in (sweep.by_cause[cause], sweep.by_site_cause[(event["site"], cause)]):
            bucket["events"] += 1
            bucket["planned_events" if planned else "unplanned_events"] += 1
            bucket["open_events"] += int(event["open"])
            bucket["gross_ws"] += event["gross_ws"]
    return by_site


def _load_curtailments(sweep: Sweep, rows: list[dict[str, Any]]) -> dict[str, list[Event]]:
    by_site: dict[str, list[Event]] = defaultdict(list)
    for row in rows:
        if row["status"] != "active":
            sweep.cancelled_curtailments += 1
            continue
        clipped = clip(str(row["starts_at"]), str(row["ends_at"]), sweep.start, sweep.end)
        site = sweep.sites[str(row["site"])]
        event: Event = {
            "source": "curtailment",
            "code": str(row["code"]),
            "site": str(row["site"]),
            "asset": None,
            "kind": None,
            "cause": "curtailment",
            "record_cause": "curtailment",
            "planned": False,
            "open": False,
            "clipped": clipped,
            "rated_w": site["rated_w"],
            "limit_w": int(row["limit_w"]),
            "gross_ws": max(0, site["rated_w"] - int(row["limit_w"])) * seconds(clipped),
            "bucket": defaultdict(int),
        }
        sweep.events.append(event)
        by_site[event["site"]].append(event)
        for bucket in (
            sweep.by_cause["curtailment"],
            sweep.by_site_cause[(event["site"], "curtailment")],
        ):
            bucket["events"] += 1
            bucket["unplanned_events"] += 1
    return by_site


def _load_context(sweep: Sweep, faults: list[dict[str, Any]], work: list[dict[str, Any]]) -> None:
    for row in faults:
        bucket = sweep.context[str(row["site"])]
        bucket["faults_overlapping"] += 1
        bucket["critical_faults_overlapping"] += int(row["severity"] == "critical")
        bucket["faults_unresolved_at_end"] += int(
            not row["resolved_at"] or parse_instant(str(row["resolved_at"])) >= sweep.end
        )
    for row in work:
        bucket = sweep.context[str(row["site"])]
        clipped = clip(
            str(row["scheduled_start"]), str(row["scheduled_end"]), sweep.start, sweep.end
        )
        bucket["maintenance_work_orders"] += 1
        bucket[f"{row['kind']}_work_orders"] += 1
        bucket["scheduled_maintenance_seconds"] += seconds(clipped)


def run_sweep(
    store: Store,
    *,
    start_text: str,
    end_text: str,
    site_code: str | None,
    max_loss_bp: int | None,
    top: int,
) -> Sweep:
    """Validate inputs, run the five batched queries, sweep every site."""
    start, end = parse_bound(start_text, "from"), parse_bound(end_text, "to")
    start_stamp, end_stamp = window_stamps(start, end, "availability loss period")
    optional_bp(max_loss_bp, "max_loss_bp")
    validate.require_range("availability_loss", "top", top, 1, 100)
    params = site_filter_params(store, site_code)
    sweep = Sweep(start, end)
    _load_sites(sweep, store.fetch_all(_SITES_SQL, tuple(params)))
    outages = _load_outages(sweep, store.fetch_all(_OUTAGES_SQL, (*params, end_stamp, start_stamp)))
    curtails = _load_curtailments(
        sweep, store.fetch_all(_CURTAIL_SQL, (*params, end_stamp, start_stamp))
    )
    for code in sweep.sites:
        sweep_site(sweep, code, outages[code], curtails[code])
        sweep.by_site[code]["gross_ws"] = sum(
            sweep.by_site_cause[(code, name)]["gross_ws"] for name in CATEGORIES
        )
    _load_context(
        sweep,
        store.fetch_all(_FAULTS_SQL, (*params, end_stamp, start_stamp)),
        store.fetch_all(_WORK_SQL, (*params, end_stamp, start_stamp)),
    )
    return sweep
