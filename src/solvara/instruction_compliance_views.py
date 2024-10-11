"""Presentation for the grid instruction compliance report.

Verdicts, per-site rollups, violation episodes and the fleet rollup
are shaped here from the exact accumulators the sweep in
``instruction_compliance`` produces; rounding half-up happens only in
this module, at presentation.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from fractions import Fraction
from typing import Any

from solvara.render import Payload
from solvara.timeutil import format_instant, parse_instant
from solvara.units import format_bp, format_kwh, ratio_bp

_BINDING = ("issued", "acknowledged", "complied", "verified")


def _round(value: Fraction) -> int:
    """Half-up rounding of a non-negative exact quantity."""
    return int(value + Fraction(1, 2))


def _seconds(start: datetime, end: datetime) -> int:
    return int((end - start).total_seconds())


def _latency(later: object, earlier: object) -> int | None:
    if not later or not earlier:
        return None
    return _seconds(parse_instant(str(earlier)), parse_instant(str(later)))


def present_instruction(item: dict[str, Any], end: datetime) -> Payload:
    row = item["row"]
    limit_w = int(row["limit_w"]) if row["limit_w"] is not None else None
    assessed, unassessed = int(item["assessed"]), int(item["unassessed"])
    if not item["binding"]:
        verdict = (
            "not_applicable"
            if row["kind"] == "reconnect" and row["status"] in _BINDING
            else "excluded"
        )
    elif item["violation_seconds"]:
        verdict = "violated"
    elif not assessed:
        verdict = "unassessed"
    elif unassessed or item["partial"]:
        verdict = "partial"
    else:
        verdict = "compliant"
    measured = int(row["measured_peak_w"]) if row["measured_peak_w"] is not None else None
    disagrees: bool | None = None
    if measured is not None and limit_w is not None and assessed:
        disagrees = (measured <= limit_w) == bool(item["violation_seconds"])
    excess_wh, metered_wh = _round(item["excess"]), _round(item["metered"])
    compliance_bp = (
        ratio_bp(assessed - int(item["violation_seconds"]), assessed) if assessed else None
    )
    return {
        "instruction": row["code"],
        "site": row["site_code"],
        "agreement": row["agreement_code"],
        "kind": row["kind"],
        "status": row["status"],
        "starts_at": row["starts_at"],
        "ends_at": row["ends_at"],
        "clipped_from": format_instant(item["clipped"][0]),
        "clipped_to": format_instant(item["clipped"][1]),
        "window_seconds": _seconds(item["clipped"][0], item["clipped"][1])
        if item["clipped"][1] > item["clipped"][0]
        else 0,
        "limit_w": limit_w,
        "reason": row["reason"],
        "curtailment": row["curtailment_code"],
        "verdict": verdict,
        "assessed_seconds": assessed,
        "unassessed_seconds": unassessed,
        "violation_seconds": int(item["violation_seconds"]),
        "violation_count": len(item["episodes"]),
        "excess_wh": excess_wh,
        "excess_kwh": format_kwh(excess_wh),
        "metered_export_wh": metered_wh,
        "allowed_wh": _round(item["allowed"]),
        "peak_average_w": _round(item["peak"]) if assessed else None,
        "headroom_w": limit_w - _round(item["peak"]) if assessed and limit_w is not None else None,
        "compliance_bp": compliance_bp,
        "compliance_percent": format_bp(compliance_bp),
        "excess_bp_of_metered": ratio_bp(excess_wh, metered_wh) if metered_wh else None,
        "partial": bool(item["partial"]),
        "meters": sorted(item["meters"]),
        "concurrent_instructions": sorted(item["concurrent"]),
        "tightest_concurrent_limit_w": item["tightest_concurrent"],
        "unanswered": row["status"] == "issued",
        "unanswered_started": row["status"] == "issued"
        and parse_instant(str(row["starts_at"])) < end,
        "acknowledge_latency_seconds": _latency(row["acknowledged_at"], row["issued_at"]),
        "comply_latency_seconds": _latency(row["complied_at"], row["issued_at"]),
        "measured_peak_w": measured,
        "verified_compliant": None if measured is None or limit_w is None else measured <= limit_w,
        "verification_disagrees": disagrees,
    }


def group_rows(items: list[Payload], key: str) -> list[Payload]:
    grouped: dict[str, list[Payload]] = defaultdict(list)
    for item in items:
        grouped[str(item[key])].append(item)
    return [
        {
            key: name,
            "instruction_count": len(rows),
            "violated_count": sum(r["verdict"] == "violated" for r in rows),
            "violation_count": sum(int(r["violation_count"]) for r in rows),
            "excess_wh": sum(int(r["excess_wh"]) for r in rows),
        }
        for name, rows in sorted(grouped.items())
    ]


def present_site(site: Any, phys: dict[str, Any], presented: list[Payload]) -> Payload:
    """One site's rollup: physical excess plus attributed instruction sums."""
    code = str(site["code"])
    mine = [p for p in presented if p["site"] == code]
    binding = [p for p in mine if p["verdict"] not in ("excluded", "not_applicable")]
    assessed = sum(int(p["assessed_seconds"]) for p in binding)
    violated_secs = sum(int(p["violation_seconds"]) for p in binding)
    worst = max(binding, key=lambda p: (int(p["excess_wh"]), str(p["instruction"])), default=None)
    if any(p["verdict"] == "violated" for p in binding):
        verdict = "violated"
    elif binding and not assessed:
        verdict = "unassessed"
    elif any(p["verdict"] in ("partial", "unassessed") for p in binding) or phys["partial"]:
        verdict = "partial"
    elif binding:
        verdict = "compliant"
    else:
        verdict = "no_instructions"
    excess_wh = _round(phys["excess"])
    bp = ratio_bp(assessed - violated_secs, assessed) if assessed else None
    return {
        "site": code,
        "status": site["status"],
        "verdict": verdict,
        "instruction_count": len(mine),
        "binding_count": len(binding),
        "violated_instruction_count": sum(p["verdict"] == "violated" for p in binding),
        "violation_count": sum(int(p["violation_count"]) for p in binding),
        "physical_violation_episodes": len(phys["episodes"]),
        "violation_seconds": violated_secs,
        "physical_violation_seconds": int(phys["violation_seconds"]),
        "excess_wh": excess_wh,
        "excess_kwh": format_kwh(excess_wh),
        "attributed_excess_wh": sum(int(p["excess_wh"]) for p in binding),
        "metered_during_instructions_wh": _round(phys["metered"]),
        "allowed_wh": _round(phys["allowed"]),
        "assessed_seconds": int(phys["assessed"]),
        "unassessed_seconds": int(phys["unassessed"]),
        "assessed_instruction_seconds": assessed,
        "unassessed_instruction_seconds": sum(int(p["unassessed_seconds"]) for p in binding),
        "compliance_bp": bp,
        "compliance_percent": format_bp(bp),
        "peak_average_w": _round(phys["peak"]) if phys["assessed"] else None,
        "partial": bool(phys["partial"]),
        "export_meters": phys["expected_meters"],
        "worst_instruction": worst["instruction"] if worst and worst["violation_count"] else None,
    }


def build_violations(items: list[dict[str, Any]], presented: list[Payload]) -> list[Payload]:
    """Every attributed violation episode, worst excess first."""
    violations: list[Payload] = []
    for item, shown in zip(items, presented, strict=True):
        for ep in item["episodes"]:
            excess_wh = _round(ep["excess"])
            violations.append(
                {
                    "instruction": shown["instruction"],
                    "site": shown["site"],
                    "kind": shown["kind"],
                    "status": shown["status"],
                    "from": format_instant(ep["start"]),
                    "to": format_instant(ep["end"]),
                    "seconds": _seconds(ep["start"], ep["end"]),
                    "limit_w": ep["limit_w"],
                    "peak_average_w": _round(ep["peak"]),
                    "excess_wh": excess_wh,
                    "excess_kwh": format_kwh(excess_wh),
                    "meters": sorted(ep["meters"]),
                }
            )
    violations.sort(key=lambda v: (-int(v["excess_wh"]), str(v["from"]), str(v["instruction"])))
    return violations


def build_rollup(presented: list[Payload], site_payloads: list[Payload], partial: bool) -> Payload:
    """Fleet totals; physical excess sums sites, attributed sums instructions."""
    binding = [p for p in presented if p["verdict"] not in ("excluded", "not_applicable")]
    assessed = sum(int(p["assessed_seconds"]) for p in binding)
    violated_secs = sum(int(p["violation_seconds"]) for p in binding)
    excess_wh = sum(int(p["excess_wh"]) for p in site_payloads)
    bp = ratio_bp(assessed - violated_secs, assessed) if assessed else None
    return {
        "site_count": len(site_payloads),
        "instruction_count": len(presented),
        "binding_count": len(binding),
        "excluded_count": sum(p["verdict"] == "excluded" for p in presented),
        "not_applicable_count": sum(p["verdict"] == "not_applicable" for p in presented),
        "violated_instruction_count": sum(p["verdict"] == "violated" for p in binding),
        "compliant_instruction_count": sum(p["verdict"] == "compliant" for p in binding),
        "partial_instruction_count": sum(p["verdict"] == "partial" for p in binding),
        "unassessed_instruction_count": sum(p["verdict"] == "unassessed" for p in binding),
        "violation_count": sum(int(p["violation_count"]) for p in binding),
        "physical_violation_episodes": sum(
            int(p["physical_violation_episodes"]) for p in site_payloads
        ),
        "violation_seconds": violated_secs,
        "physical_violation_seconds": sum(
            int(p["physical_violation_seconds"]) for p in site_payloads
        ),
        "excess_wh": excess_wh,
        "excess_kwh": format_kwh(excess_wh),
        "attributed_excess_wh": sum(int(p["excess_wh"]) for p in binding),
        "metered_during_instructions_wh": sum(
            int(p["metered_during_instructions_wh"]) for p in site_payloads
        ),
        "allowed_wh": sum(int(p["allowed_wh"]) for p in site_payloads),
        "assessed_seconds": sum(int(p["assessed_seconds"]) for p in site_payloads),
        "unassessed_seconds": sum(int(p["unassessed_seconds"]) for p in site_payloads),
        "assessed_instruction_seconds": assessed,
        "unassessed_instruction_seconds": sum(
            int(p["unassessed_instruction_seconds"]) for p in site_payloads
        ),
        "compliance_bp": bp,
        "compliance_percent": format_bp(bp),
        "unanswered_count": sum(bool(p["unanswered"]) for p in presented),
        "unanswered_started_count": sum(bool(p["unanswered_started"]) for p in presented),
        "verification_disagreement_count": sum(
            p["verification_disagrees"] is True for p in presented
        ),
        "partial": partial,
    }
