"""Maintenance effectiveness over a window, by asset kind and fleet.

Deepens the neighbouring reads without restating them: ``report
asset`` one asset's outage MTBF/MTTR, ``outage reliability`` site
availability, ``fault aging`` open faults, ``work backlog`` open
orders. None joins completed work, repairs and repeat failures.

Exact method, half-open window ``[start, end)``. Scope is the
installed base (assets neither ``planned`` nor ``decommissioned``,
as in ``outage reliability``), optionally one site; records on
other assets are excluded so every figure describes the same
fleet. A failure is a fault detected in the window. Exposure is
in-scope assets x window seconds; operating seconds subtract the
per-asset union of unplanned outage seconds clipped to the window
(planned union reported separately, never charged), so MTBF is
operating seconds floored per failure -- ``None`` with no
failures, never a flattering infinity. MTTR is the half-up mean
(median alongside) of ``resolved_at - detected_at`` for the
detected cohort validly resolved, whenever that resolution falls;
unresolved and inconsistent cohort faults are counted, flagged,
and never enter the mean. A repeat failure is a cohort fault
detected within ``repeat_window_days`` after the latest prior
repair on the same asset -- a validly resolved fault or a
completed corrective work order (preventive/upgrade completions
are not repairs); the prior repair may precede the window, and
the lookback reaches exactly one repeat window before it. Repeat
rate is repeats per cohort fault, ``None`` with no faults.
Planned vs unplanned share is the completed-work cohort
(``completed_at`` in the window): preventive planned, corrective
unplanned, upgrade neither. Attention (exit 1) is a repeat rate
strictly above ``max_repeat_rate_bp`` on the exact fraction, for
the fleet or any asset kind; exactly at the ceiling passes and an
undefined rate is not judged. Four batched queries (assets,
faults, work orders, outage windows) feed everything, read-only.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from solvara import reporting
from solvara.assets import ASSET_KINDS
from solvara.availability import union_seconds
from solvara.errors import ValidationError
from solvara.maintenance_effectiveness_rollups import inconsistent_row, summarize
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Store
from solvara.timeutil import format_instant, parse_instant, window_stamps
from solvara.units import require_bp

DEFAULT_MAX_REPEAT_RATE_BP, DEFAULT_REPEAT_WINDOW_DAYS, DEFAULT_TOP = 2000, 30, 10
MAX_REPEAT_WINDOW_DAYS = 3650
_JOIN = (
    " JOIN assets ON assets.id = {t}.asset_id JOIN sites ON sites.id = assets.site_id"
    " WHERE assets.status NOT IN ('planned', 'decommissioned')"
    " AND (? IS NULL OR assets.site_id = ?)"
)


def effectiveness_report(
    store: Store,
    *,
    start: datetime,
    end: datetime,
    site_code: str | None = None,
    max_repeat_rate_bp: int = DEFAULT_MAX_REPEAT_RATE_BP,
    repeat_window_days: int = DEFAULT_REPEAT_WINDOW_DAYS,
    top: int = DEFAULT_TOP,
) -> Payload:
    """Per-kind/fleet effectiveness over ``[start, end)``; read-only."""
    start_stamp, end_stamp = window_stamps(start, end, "effectiveness window")
    require_bp(
        max_repeat_rate_bp,
        "max_repeat_rate_bp",
        message="max-repeat-rate-bp must be between 0 and 10000",
    )
    if not 0 <= repeat_window_days <= MAX_REPEAT_WINDOW_DAYS:
        raise ValidationError(
            f"repeat-window-days must be 0..{MAX_REPEAT_WINDOW_DAYS}", code="bad_repeat_window"
        )
    if top < 0:
        raise ValidationError("top must not be negative", code="negative_value")
    window_seconds = int((end - start).total_seconds())
    try:
        lookback_stamp = format_instant(start - timedelta(days=repeat_window_days))
    except OverflowError:  # lookback before year 1 sorts before every stamp
        lookback_stamp = ""
    site_id = int(get_site_row(store, site_code)["id"]) if site_code else None
    assets = store.fetch_all(
        "SELECT assets.code, assets.kind FROM assets JOIN sites ON sites.id = assets.site_id"
        " WHERE assets.status NOT IN ('planned', 'decommissioned')"
        " AND (? IS NULL OR assets.site_id = ?) ORDER BY sites.code, assets.code",
        (site_id, site_id),
    )
    kind_of = {str(a["code"]): str(a["kind"]) for a in assets}
    fault_rows = store.fetch_all(
        "SELECT faults.code, faults.detected_at, faults.resolved_at, faults.severity,"  # noqa: S608 - constant fragments, bound values
        " faults.status, assets.code AS asset_code, assets.kind AS asset_kind,"
        " sites.code AS site_code FROM faults"
        + _JOIN.format(t="faults")
        + " AND faults.detected_at < ? AND (faults.detected_at >= ?"
        " OR (faults.status = 'resolved' AND faults.resolved_at >= ?))"
        " ORDER BY faults.detected_at, faults.code",
        (site_id, site_id, end_stamp, start_stamp, lookback_stamp),
    )
    work_rows = store.fetch_all(
        "SELECT work_orders.code, work_orders.kind, work_orders.status,"  # noqa: S608 - constant fragments, bound values
        " work_orders.completed_at, assets.code AS asset_code,"
        " assets.kind AS asset_kind, sites.code AS site_code FROM work_orders"
        + _JOIN.format(t="work_orders")
        + " AND ((work_orders.status = 'completed' AND work_orders.completed_at >= ?"
        " AND work_orders.completed_at < ?)"
        " OR (work_orders.status = 'completed' AND work_orders.completed_at IS NULL)"
        " OR (work_orders.status != 'completed' AND work_orders.completed_at IS NOT NULL))"
        " ORDER BY work_orders.completed_at, work_orders.code",
        (site_id, site_id, lookback_stamp, end_stamp),
    )
    # Repair events per asset: valid fault resolutions and completed
    # corrective work, each (instant, source, code) for tie-breaking.
    repairs: dict[str, list[tuple[datetime, str, str]]] = {}
    for row in fault_rows:
        if row["status"] == "resolved" and row["resolved_at"]:
            detected = parse_instant(str(row["detected_at"]))
            resolved = parse_instant(str(row["resolved_at"]))
            if resolved >= detected:
                repairs.setdefault(str(row["asset_code"]), []).append(
                    (resolved, "fault", str(row["code"]))
                )
    work_cohort: list[Payload] = []
    inconsistent: list[Payload] = []
    for row in work_rows:
        stamp = row["completed_at"]
        if row["status"] != "completed" or stamp is None:
            reason = "completed_without_stamp" if stamp is None else "stamp_without_completion"
            inconsistent.append(inconsistent_row("work_order", row, reason))
            continue
        completed = parse_instant(str(stamp))
        if row["kind"] == "corrective":
            repairs.setdefault(str(row["asset_code"]), []).append(
                (completed, "work_order", str(row["code"]))
            )
        if completed >= start:
            work_cohort.append({"kind": row["kind"], "asset_kind": row["asset_kind"]})
    for events in repairs.values():
        events.sort()
    cohort: list[Payload] = []
    repeats: list[Payload] = []
    for row in fault_rows:
        detected = parse_instant(str(row["detected_at"]))
        if detected < start:
            continue
        repair_seconds: int | None = None
        if row["status"] == "resolved" and row["resolved_at"]:
            resolved = parse_instant(str(row["resolved_at"]))
            if resolved >= detected:
                repair_seconds = int((resolved - detected).total_seconds())
            else:
                inconsistent.append(inconsistent_row("fault", row, "resolved_before_detected"))
        elif row["status"] == "resolved":
            inconsistent.append(inconsistent_row("fault", row, "resolved_without_stamp"))
        elif row["resolved_at"]:
            inconsistent.append(inconsistent_row("fault", row, "open_with_resolved_at"))
        cohort.append(
            {
                "asset_kind": row["asset_kind"],
                "severity": row["severity"],
                "repair_seconds": repair_seconds,
            }
        )
        prior = [
            event
            for event in repairs.get(str(row["asset_code"]), [])
            if event[0] <= detected and not (event[1] == "fault" and event[2] == row["code"])
        ]
        if prior:
            repaired_at, source, repair_code = prior[-1]
            gap = int((detected - repaired_at).total_seconds())
            if gap <= repeat_window_days * 86_400:
                repeats.append(
                    {
                        "code": row["code"],
                        "asset": row["asset_code"],
                        "site": row["site_code"],
                        "asset_kind": row["asset_kind"],
                        "severity": row["severity"],
                        "detected_at": row["detected_at"],
                        "prior_repair_kind": source,
                        "prior_repair_code": repair_code,
                        "prior_repair_at": format_instant(repaired_at),
                        "gap_seconds": gap,
                        "gap_days": gap // 86_400,
                    }
                )
    intervals: dict[str, dict[bool, list[tuple[datetime, datetime]]]] = {}
    for window in reporting.outage_windows(store, start=start, end=end, site_id=site_id):
        if str(window["asset"]) not in kind_of:
            continue
        outage_start = max(parse_instant(str(window["starts_at"])), start)
        raw_end = parse_instant(str(window["ends_at"])) if window["ends_at"] else end
        bucket = intervals.setdefault(str(window["asset"]), {True: [], False: []})
        bucket[bool(window["planned"])].append((outage_start, min(raw_end, end)))
    down: dict[str, list[int]] = {kind: [0, 0] for kind in ASSET_KINDS}
    for asset, bucket in intervals.items():
        down[kind_of[asset]][0] += union_seconds(bucket[False])
        down[kind_of[asset]][1] += union_seconds(bucket[True])

    def block(kind: str) -> Payload:
        members = assets if kind == "fleet" else [a for a in assets if a["kind"] == kind]

        def pick(rows: list[Payload]) -> list[Payload]:
            return rows if kind == "fleet" else [r for r in rows if r["asset_kind"] == kind]

        totals = (
            (sum(e[0] for e in down.values()), sum(e[1] for e in down.values()))
            if kind == "fleet"
            else (down[kind][0], down[kind][1])
        )
        return summarize(
            kind,
            len(members),
            window_seconds,
            pick(cohort),
            pick(repeats),
            pick(work_cohort),
            totals,
            max_repeat_rate_bp,
        )

    by_kind = [block(kind) for kind in ASSET_KINDS]
    rollup = block("fleet")
    kinds_over = [row["kind"] for row in by_kind if row["over_repeat_threshold"]]
    attention = bool(rollup["over_repeat_threshold"] or kinds_over)
    inconsistent.sort(key=lambda r: (str(r["source"]), str(r["code"])))
    return {
        "from": start_stamp,
        "to": end_stamp,
        "window_seconds": window_seconds,
        "site": site_code,
        "max_repeat_rate_bp": max_repeat_rate_bp,
        "repeat_window_days": repeat_window_days,
        "top": top,
        "rollup": rollup,
        "by_kind": by_kind,
        "kinds_over_threshold": kinds_over,
        "repeat_faults": repeats[:top],
        "repeat_faults_total": len(repeats),
        "inconsistent": inconsistent,
        "attention_required": attention,
        "compliant": not attention,
    }
