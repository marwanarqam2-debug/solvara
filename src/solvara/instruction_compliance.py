"""Read-only grid instruction compliance over a half-open window.

Where ``grid_reports.compliance_report`` replays one site's export
intervals against the *effective* ceiling (every source), this report
attributes metered export to the operator *instructions* themselves,
fleet-wide: each binding instruction clipped to ``[from, to)`` is swept
against the summed average power of the site's export-meter intervals,
so overlapping instructions and overlapping meters never double-count
the physical excess, while each instruction still carries its own
attributed excess against its own ceiling. Rejected/cancelled orders
bind nothing and reconnect orders carry no ceiling; both are counted,
never silently assessed. Binding time with no covering export interval
is unassessed, and estimated/reset intervals or a silent export meter
make the answer partial -- neither is reported as clean compliance.

Four batched queries (sites, instructions, export meters, readings)
feed the whole report; there is no per-instruction or per-meter query.
Energy arithmetic is exact (``Fraction`` watt-hours) and rounded
half-up only when presented, so rounded parts may differ from a
rounded total by a watt-hour.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from fractions import Fraction
from itertools import pairwise
from typing import Any

from solvara import validate
from solvara.instruction_compliance_sweep import sweep_site
from solvara.instruction_compliance_views import (
    _seconds,
    build_rollup,
    build_violations,
    group_rows,
    present_instruction,
    present_site,
)
from solvara.outage_reliability import parse_bound
from solvara.render import Payload
from solvara.sites import site_filter_params
from solvara.store import Row, Store
from solvara.timeutil import parse_instant, window_stamps

_BINDING = ("issued", "acknowledged", "complied", "verified")
_SITES_SQL = "SELECT code, status FROM sites WHERE (? IS NULL OR code = ?) ORDER BY code"
_INSTRUCTIONS_SQL = (
    "SELECT i.*, s.code AS site_code, a.code AS agreement_code"
    " FROM grid_instructions i JOIN sites s ON s.id = i.site_id"
    " LEFT JOIN grid_agreements a ON a.id = i.agreement_id"
    " WHERE (? IS NULL OR s.code = ?) AND i.starts_at < ? AND i.ends_at > ?"
    " ORDER BY s.code, i.starts_at, i.code"
)
_METERS_SQL = (
    "SELECT m.id, m.code, m.status, m.multiplier, s.code AS site_code"
    " FROM meters m JOIN sites s ON s.id = m.site_id"
    " WHERE (? IS NULL OR s.code = ?) AND m.kind = 'export'"
    " ORDER BY s.code, m.code"
)
# Readings inside the window plus, per meter, the last reading before it
# (the start of the interval covering the window opening) and the first
# at/after its end (the end of the interval covering the close), so the
# included readings per meter are one consecutive run.
_READINGS_SQL = (
    "SELECT r.meter_id, r.at, r.cumulative_wh, r.quality, r.is_reset"
    " FROM readings r JOIN meters m ON m.id = r.meter_id"
    " JOIN sites s ON s.id = m.site_id"
    " WHERE (? IS NULL OR s.code = ?) AND m.kind = 'export' AND ("
    " (r.at >= ? AND r.at < ?)"
    " OR r.id = (SELECT r2.id FROM readings r2 WHERE r2.meter_id = r.meter_id"
    "   AND r2.at < ? ORDER BY r2.at DESC LIMIT 1)"
    " OR r.id = (SELECT r3.id FROM readings r3 WHERE r3.meter_id = r.meter_id"
    "   AND r3.at >= ? ORDER BY r3.at LIMIT 1))"
    " ORDER BY s.code, m.code, r.at"
)


def _intervals(
    meters: list[Row], readings: list[Row], issues: list[str]
) -> dict[str, list[dict[str, Any]]]:
    """Export intervals per site from consecutive cumulative readings."""
    by_meter: dict[int, list[Row]] = defaultdict(list)
    for row in readings:
        by_meter[int(row["meter_id"])].append(row)
    per_site: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for meter in meters:
        rows = by_meter.get(int(meter["id"]), [])
        for previous, row in pairwise(rows):
            begin, finish = parse_instant(str(previous["at"])), parse_instant(str(row["at"]))
            if finish <= begin:
                issues.append(f"{meter['code']}: non-increasing reading at {row['at']}")
                continue
            multiplier = int(meter["multiplier"])
            if row["is_reset"]:
                energy, partial = int(row["cumulative_wh"]) * multiplier, True
            else:
                energy = (int(row["cumulative_wh"]) - int(previous["cumulative_wh"])) * multiplier
                partial = "estimated" in (row["quality"], previous["quality"])
            if energy < 0:
                issues.append(f"{meter['code']}: counter fell without a reset at {row['at']}")
                continue
            per_site[str(meter["site_code"])].append(
                {
                    "meter": str(meter["code"]),
                    "start": begin,
                    "end": finish,
                    "energy_wh": energy,
                    "partial": partial,
                    "power_w": Fraction(energy * 3600, _seconds(begin, finish)),
                }
            )
    return per_site


def _new_instruction(row: Row, start: datetime, end: datetime, issues: list[str]) -> dict[str, Any]:
    clipped = (
        max(parse_instant(str(row["starts_at"])), start),
        min(parse_instant(str(row["ends_at"])), end),
    )
    binding = str(row["status"]) in _BINDING and row["limit_w"] is not None
    if str(row["status"]) in _BINDING and row["kind"] != "reconnect" and row["limit_w"] is None:
        issues.append(f"{row['code']}: binding {row['kind']} instruction has no limit")
    if clipped[1] <= clipped[0]:
        issues.append(f"{row['code']}: instruction window is empty when clipped")
        binding = False
    return {
        "row": row,
        "clipped": clipped,
        "binding": binding,
        "assessed": 0,
        "unassessed": 0,
        "violation_seconds": 0,
        "excess": Fraction(0),
        "metered": Fraction(0),
        "allowed": Fraction(0),
        "peak": Fraction(0),
        "partial": False,
        "episodes": [],
        "open_episode": None,
        "meters": set(),
        "concurrent": set(),
        "tightest_concurrent": None,
    }


def instruction_compliance_report(
    store: Store,
    *,
    start_text: str,
    end_text: str,
    site_code: str | None = None,
    top: int = 10,
) -> Payload:
    """Operator instructions vs metered export, per site and fleet-wide."""
    start, end = parse_bound(start_text, "from"), parse_bound(end_text, "to")
    start_stamp, end_stamp = window_stamps(start, end, "instruction compliance period")
    validate.require_range("instruction_compliance", "top", top, 1, 100)
    params = site_filter_params(store, site_code)
    sites = store.fetch_all(_SITES_SQL, tuple(params))
    rows = store.fetch_all(_INSTRUCTIONS_SQL, (*params, end_stamp, start_stamp))
    meters = store.fetch_all(_METERS_SQL, tuple(params))
    readings = store.fetch_all(
        _READINGS_SQL, (*params, start_stamp, end_stamp, start_stamp, end_stamp)
    )
    issues: list[str] = []
    intervals = _intervals(meters, readings, issues)
    items = [_new_instruction(row, start, end, issues) for row in rows]
    by_site_items: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in items:
        by_site_items[str(item["row"]["site_code"])].append(item)
    physical = {
        str(site["code"]): sweep_site(
            str(site["code"]),
            by_site_items.get(str(site["code"]), []),
            intervals.get(str(site["code"]), []),
            start,
            end,
        )
        for site in sites
    }
    presented = [present_instruction(item, end) for item in items]
    site_payloads = [present_site(site, physical[str(site["code"])], presented) for site in sites]
    site_payloads.sort(key=lambda p: (-int(p["excess_wh"]), str(p["site"])))
    violations = build_violations(items, presented)
    partial = any(p["partial"] for p in site_payloads) or bool(issues)
    rollup = build_rollup(presented, site_payloads, partial)
    attention = bool(
        rollup["violation_count"]
        or rollup["unassessed_seconds"]
        or partial
        or rollup["unanswered_started_count"]
        or rollup["verification_disagreement_count"]
    )
    return {
        "from": start_stamp,
        "to": end_stamp,
        "site": site_code,
        "top": top,
        "attention_required": attention,
        "partial": partial,
        "data_issues": sorted(set(issues)),
        "sites_with_violations": [p["site"] for p in site_payloads if p["violation_count"]],
        "rollup": rollup,
        "by_site": site_payloads,
        "by_kind": group_rows(presented, "kind"),
        "by_status": group_rows(presented, "status"),
        "instructions": presented,
        "violations": violations[:top],
        "violation_episodes_total": len(violations),
    }
