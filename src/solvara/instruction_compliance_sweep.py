"""Segment sweep for grid instruction compliance.

Boundaries are every binding instruction edge and export-interval
edge clipped to the report window, so each segment has a constant set
of active instructions and a constant summed metered power. Physical
excess binds at the tightest active ceiling (overlaps never
double-count); attributed excess is kept per instruction.
"""

from __future__ import annotations

from datetime import datetime
from fractions import Fraction
from itertools import pairwise
from typing import Any

from solvara.instruction_compliance_views import _seconds


def _episode(
    owner: dict[str, Any],
    seg: tuple[datetime, datetime],
    power: Fraction,
    limit_w: int,
    excess: Fraction,
    meters: list[str],
) -> None:
    """Extend the owner's open violation episode or start a new one."""
    open_ep = owner["open_episode"]
    if open_ep is not None and open_ep["end"] == seg[0]:
        open_ep["end"] = seg[1]
        open_ep["excess"] += excess
        open_ep["peak"] = max(open_ep["peak"], power)
        open_ep["meters"].update(meters)
        return
    episode = {
        "start": seg[0],
        "end": seg[1],
        "excess": excess,
        "peak": power,
        "limit_w": limit_w,
        "meters": set(meters),
    }
    owner["episodes"].append(episode)
    owner["open_episode"] = episode


def sweep_site(
    site: str,
    items: list[dict[str, Any]],
    intervals: list[dict[str, Any]],
    start: datetime,
    end: datetime,
) -> dict[str, Any]:
    """Sweep one site's binding instructions against its export intervals."""
    binding = [item for item in items if item["binding"]]
    expected = {iv["meter"] for iv in intervals if iv["start"] < end and iv["end"] > start}
    points = {start, end}
    for item in binding:
        points.update(item["clipped"])
    for iv in intervals:
        points.add(max(iv["start"], start))
        points.add(min(iv["end"], end))
    physical: dict[str, Any] = {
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
    }
    for seg_start, seg_end in pairwise(sorted(p for p in points if start <= p <= end)):
        active = [i for i in binding if i["clipped"][0] <= seg_start < i["clipped"][1]]
        if not active:
            continue
        seconds = _seconds(seg_start, seg_end)
        covering = [iv for iv in intervals if iv["start"] <= seg_start < iv["end"]]
        for item in active:
            others = [o for o in active if o is not item]
            item["concurrent"].update(str(o["row"]["code"]) for o in others)
            limits = [int(o["row"]["limit_w"]) for o in others]
            if limits:
                current = item["tightest_concurrent"]
                item["tightest_concurrent"] = min([*limits, current] if current else limits)
        if not covering:
            physical["unassessed"] += seconds
            for item in active:
                item["unassessed"] += seconds
                item["open_episode"] = None
            physical["open_episode"] = None
            continue
        power = sum((iv["power_w"] for iv in covering), Fraction(0))
        meters = sorted({iv["meter"] for iv in covering})
        partial = any(iv["partial"] for iv in covering) or set(meters) != expected
        tightest = min(int(i["row"]["limit_w"]) for i in active)
        physical["assessed"] += seconds
        physical["metered"] += power * seconds / 3600
        physical["allowed"] += Fraction(tightest * seconds, 3600)
        physical["peak"] = max(physical["peak"], power)
        physical["partial"] = physical["partial"] or partial
        if power > tightest:
            excess = (power - tightest) * seconds / 3600
            physical["violation_seconds"] += seconds
            physical["excess"] += excess
            _episode(physical, (seg_start, seg_end), power, tightest, excess, meters)
        else:
            physical["open_episode"] = None
        for item in active:
            limit_w = int(item["row"]["limit_w"])
            item["assessed"] += seconds
            item["metered"] += power * seconds / 3600
            item["allowed"] += Fraction(limit_w * seconds, 3600)
            item["peak"] = max(item["peak"], power)
            item["partial"] = item["partial"] or partial
            item["meters"].update(meters)
            if power > limit_w:
                excess = (power - limit_w) * seconds / 3600
                item["violation_seconds"] += seconds
                item["excess"] += excess
                _episode(item, (seg_start, seg_end), power, limit_w, excess, meters)
            else:
                item["open_episode"] = None
    physical["site"] = site
    physical["expected_meters"] = sorted(expected)
    return physical
