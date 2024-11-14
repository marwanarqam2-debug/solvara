"""Read-only site energy balance (closure) report over a window.

Meter intervals ending in ``(from, to]`` sum per site/kind
(generation/export/import/charge/discharge), so readings on both
bounds measure exactly the window. Sources = generated + imported +
discharge; metered sinks = exported + charge. The residual
``sources - sinks`` is unaccounted energy: auxiliary consumption plus
losses combined. No auxiliary meter kind exists, so they are never
split or invented (``auxiliary_wh``/``losses_wh`` stay ``None``).
No generation/export interval, or a negative non-reset interval
(excluded), means no honest residual: incomplete, residual ``None``,
excluded from the rollup residual. Curtailed energy never entered
the site: a memo estimate (``curtailment loss`` upper bound) beside
potential generation, never in the closure. Estimated/reset/spanning
intervals make a site partial. Exit 1 when a complete site's
|residual bp| of sources strictly exceeds ``--max-residual-bp``
(exactly at it passes; nonzero residual on zero sources has no bp
and always breaches). Constant batched queries; nothing written.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from solvara import validate
from solvara.curtailment_loss import curtailment_loss_report
from solvara.outage_reliability import parse_bound
from solvara.render import Payload
from solvara.sites import site_filter_params
from solvara.store import Row, Store
from solvara.timeutil import window_stamps
from solvara.units import format_bp, format_kwh, ratio_bp, require_threshold_bp

DEFAULT_MAX_RESIDUAL_BP = 500
KINDS = ("generation", "export", "import", "charge", "discharge")
_FLOW = dict(
    zip(
        KINDS,
        ("generated_wh", "exported_wh", "imported_wh", "battery_charge_wh", "battery_discharge_wh"),
        strict=True,
    )
)
_SITES_SQL = (
    "SELECT s.code, s.kind, s.status, COUNT(m.id) AS meter_count FROM sites s"
    " LEFT JOIN meters m ON m.site_id = s.id WHERE (? IS NULL OR s.code = ?)"
    " GROUP BY s.id ORDER BY s.code"
)
_INTERVALS_SQL = (
    "SELECT * FROM (SELECT m.code AS m_code, m.kind, m.multiplier,"
    " s.code AS site_code, r.at, r.cumulative_wh, r.quality, r.is_reset,"
    " LAG(r.at) OVER w AS prev_at, LAG(r.cumulative_wh) OVER w AS prev_wh,"
    " LAG(r.quality) OVER w AS prev_quality FROM readings r"
    " JOIN meters m ON m.id = r.meter_id JOIN sites s ON s.id = m.site_id"
    " WHERE (? IS NULL OR s.code = ?) WINDOW w AS (PARTITION BY m.id ORDER BY r.at))"
    " WHERE prev_at IS NOT NULL AND at > ? AND at <= ? ORDER BY site_code, at, m_code"
)


def _blank() -> dict[str, Any]:
    return dict(
        flows=defaultdict(int),
        intervals=defaultdict(int),
        meters=defaultdict(set),
        estimated=0,
        resets=0,
        spanning=0,
        negative=0,
        negative_meters=set(),
    )


def _residual_bp(residual: int | None, sources: int) -> int | None:
    if residual is None or (sources == 0 and residual != 0):
        return None
    return 0 if sources == 0 else ratio_bp(residual, sources)


def _absorb(bucket: dict[str, Any], row: Row, from_stamp: str) -> None:
    kind = str(row["kind"])
    multiplier = int(row["multiplier"])
    if row["is_reset"]:
        energy = int(row["cumulative_wh"]) * multiplier
        bucket["resets"] += 1
    else:
        energy = (int(row["cumulative_wh"]) - int(row["prev_wh"])) * multiplier
    if energy < 0:
        # Metering refuses rollbacks, so this is restored/edited data:
        # exclude it and mark the site incomplete rather than netting.
        bucket["negative"] += 1
        bucket["negative_meters"].add(str(row["m_code"]))
        return
    bucket["meters"][kind].add(str(row["m_code"]))
    bucket["flows"][kind] += energy
    bucket["intervals"][kind] += 1
    if row["quality"] == "estimated" or row["prev_quality"] == "estimated":
        bucket["estimated"] += 1
    if str(row["prev_at"]) < from_stamp:
        bucket["spanning"] += 1


def _site_entry(row: Row, bucket: dict[str, Any], curtailed: Payload, max_bp: int) -> Payload:
    flows = {kind: int(bucket["flows"][kind]) for kind in KINDS}
    intervals = {kind: int(bucket["intervals"][kind]) for kind in KINDS}
    sources = flows["generation"] + flows["import"] + flows["discharge"]
    sinks = flows["export"] + flows["charge"]
    complete = intervals["generation"] > 0 and intervals["export"] > 0 and not bucket["negative"]
    residual = sources - sinks if complete else None
    residual_bp = _residual_bp(residual, sources)
    over = residual is not None and (residual_bp is None or abs(residual_bp) > max_bp)
    curtailed_wh = int(curtailed["curtailed_wh"])
    potential = flows["generation"] + curtailed_wh
    partial = any(bucket[k] for k in ("estimated", "resets", "spanning", "negative"))
    entry: Payload = {"site": row["code"], "kind": row["kind"], "status": row["status"]}
    for kind in KINDS:
        entry[_FLOW[kind]] = flows[kind]
        entry[_FLOW[kind].replace("_wh", "_kwh")] = format_kwh(flows[kind])
    entry.update(
        curtailed_wh=curtailed_wh,
        curtailed_kwh=format_kwh(curtailed_wh),
        curtailment_events=int(curtailed["event_count"]),
        potential_wh=potential,
        curtailment_bp=ratio_bp(curtailed_wh, potential),
        sources_wh=sources,
        sinks_wh=sinks,
        residual_wh=residual,
        residual_kwh=format_kwh(residual) if residual is not None else None,
        residual_bp=residual_bp,
        residual_percent=format_bp(residual_bp),
        auxiliary_wh=None,
        auxiliary_metered=False,
        losses_wh=None,
        unaccounted_wh=residual,
        export_share_bp=ratio_bp(flows["export"], flows["generation"]),
        complete=complete,
        partial=partial,
        over_threshold=over,
        meter_count=int(row["meter_count"]),
        interval_count=sum(intervals.values()),
        intervals_by_kind=intervals,
        meters_by_kind={kind: len(bucket["meters"][kind]) for kind in KINDS},
        estimated_intervals=int(bucket["estimated"]),
        reset_intervals=int(bucket["resets"]),
        spanning_intervals=int(bucket["spanning"]),
        negative_intervals=int(bucket["negative"]),
        negative_meters=sorted(bucket["negative_meters"]),
        missing_kinds=[k for k in ("generation", "export") if not intervals[k]],
    )
    return entry


def _rollup(entries: list[Payload]) -> Payload:
    complete = [e for e in entries if e["complete"]]
    residual = sum(int(e["residual_wh"]) for e in complete)
    complete_sources = sum(int(e["sources_wh"]) for e in complete)
    residual_bp = _residual_bp(residual if complete else None, complete_sources)
    rollup: Payload = {
        "site_count": len(entries),
        "complete_sites": len(complete),
        "incomplete_sites": len(entries) - len(complete),
        "partial_sites": sum(1 for e in entries if e["partial"]),
        "over_threshold_sites": sum(1 for e in entries if e["over_threshold"]),
        "interval_count": sum(int(e["interval_count"]) for e in entries),
        "residual_wh": residual if complete else None,
        "residual_kwh": format_kwh(residual) if complete else None,
        "residual_bp": residual_bp,
        "residual_percent": format_bp(residual_bp),
        "complete_sources_wh": complete_sources,
        "auxiliary_wh": None,
        "losses_wh": None,
    }
    for key in (*_FLOW.values(), "curtailed_wh", "potential_wh", "sources_wh", "sinks_wh"):
        rollup[key] = sum(int(e[key]) for e in entries)
    rollup["curtailment_bp"] = ratio_bp(int(rollup["curtailed_wh"]), int(rollup["potential_wh"]))
    rollup["export_share_bp"] = ratio_bp(int(rollup["exported_wh"]), int(rollup["generated_wh"]))
    return rollup


def _by_kind(entries: list[Payload]) -> list[Payload]:
    rows: list[Payload] = []
    for kind in KINDS:
        rows.append(
            dict(
                kind=kind,
                energy_wh=sum(int(e[_FLOW[kind]]) for e in entries),
                energy_kwh=format_kwh(sum(int(e[_FLOW[kind]]) for e in entries)),
                intervals=sum(int(e["intervals_by_kind"][kind]) for e in entries),
                meters=sum(int(e["meters_by_kind"][kind]) for e in entries),
                sites=sum(1 for e in entries if e["intervals_by_kind"][kind]),
            )
        )
    return rows


def energy_balance_report(
    store: Store,
    *,
    start_text: str,
    end_text: str,
    site_code: str | None = None,
    max_residual_bp: int = DEFAULT_MAX_RESIDUAL_BP,
    top: int = 5,
) -> Payload:
    start, end = parse_bound(start_text, "from"), parse_bound(end_text, "to")
    from_stamp, to_stamp = window_stamps(start, end, "energy balance period")
    max_residual_bp = require_threshold_bp(max_residual_bp, "max_residual_bp")
    validate.require_range("energy_balance", "top", top, 1, 100)
    params = site_filter_params(store, site_code)
    sites = store.fetch_all(_SITES_SQL, tuple(params))
    intervals = store.fetch_all(_INTERVALS_SQL, (*params, from_stamp, to_stamp))
    curtailed = curtailment_loss_report(
        store, start_text=from_stamp, end_text=to_stamp, site_code=site_code
    )
    curtailed_by_site = {str(e["site"]): e for e in curtailed["by_site"]}
    buckets: dict[str, dict[str, Any]] = {str(r["code"]): _blank() for r in sites}
    for row in intervals:
        _absorb(buckets[str(row["site_code"])], row, from_stamp)
    entries = [
        _site_entry(r, buckets[str(r["code"])], curtailed_by_site[str(r["code"])], max_residual_bp)
        for r in sites
    ]

    def _rank(entry: Payload) -> tuple[int, int, str]:
        # A complete site with no bp (nonzero residual, zero sources)
        # breaches outright and ranks first; incomplete sites last.
        if not entry["complete"]:
            return (2, 0, str(entry["site"]))
        if entry["residual_bp"] is None:
            return (0, 0, str(entry["site"]))
        return (1, -abs(int(entry["residual_bp"])), str(entry["site"]))

    entries.sort(key=_rank)
    worst = [e for e in entries if e["complete"]][:top]
    return dict(
        **{"from": from_stamp, "to": to_stamp},
        site=site_code,
        max_residual_bp=max_residual_bp,
        curtailed_estimate=True,
        attention_required=any(e["over_threshold"] for e in entries),
        sites_over_threshold=[str(e["site"]) for e in entries if e["over_threshold"]],
        incomplete_sites=[str(e["site"]) for e in entries if not e["complete"]],
        partial_sites=[str(e["site"]) for e in entries if e["partial"]],
        rollup=_rollup(entries),
        by_site=entries,
        by_kind=_by_kind(entries),
        worst_sites=[
            dict(
                site=e["site"],
                residual_wh=e["residual_wh"],
                residual_bp=e["residual_bp"],
                over_threshold=e["over_threshold"],
                partial=e["partial"],
            )
            for e in worst
        ],
    )
