"""Measurement primitives for the SLA attainment report.

Availability over a union of day intervals uses the guarantee-grade
method of ``availability.py``: capacity-weighted by rated watts,
overlapping unplanned outages unioned per asset so simultaneous
records cannot charge twice, planned outages counted separately and
never charged. A site with no installed capacity is unmeasurable
(``measured_bp`` is None), not 100%. Guarantee entries price the
shortfall with the LD formula of ``guarantees.py``. Response
attainment judges complaint acknowledgement/resolution deadlines
as of the report window end (see ``sla_attainment.py``).
"""

from __future__ import annotations

from datetime import date, datetime, time

from solvara import availability, guarantees
from solvara.render import Payload
from solvara.store import Row
from solvara.timeutil import UTC, parse_day, parse_instant
from solvara.units import format_bp, format_cents, mean_int, ratio_bp

Interval = tuple[date, date]


def intersect(a: Interval, b: Interval) -> Interval | None:
    start, end = max(a[0], b[0]), min(a[1], b[1])
    return (start, end) if start < end else None


def merge(intervals: list[Interval]) -> list[Interval]:
    merged: list[Interval] = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def measure(assets: list[Row], outages: dict[int, list[Row]], intervals: list[Interval]) -> Payload:
    """Capacity-weighted availability over a union of day intervals."""
    total_rated = sum(int(a["rated_power_w"]) for a in assets)
    seconds = sum((end - start).days for start, end in intervals) * 86_400
    result: Payload = {
        "measured_days": sum((end - start).days for start, end in intervals),
        "measured_from": min(s for s, _ in intervals).isoformat(),
        "measured_to": max(e for _, e in intervals).isoformat(),
        "installed_rated_w": total_rated,
        "asset_count": len(assets),
        "unplanned_outage_seconds": 0,
        "planned_outage_seconds": 0,
        "measured_bp": None,
        "capacity_missing": total_rated <= 0,
    }
    if total_rated <= 0:
        return result
    spans = [
        (datetime.combine(s, time.min, tzinfo=UTC), datetime.combine(e, time.min, tzinfo=UTC))
        for s, e in intervals
    ]
    weighted_down = 0
    for asset in assets:
        for planned in (False, True):
            clipped: list[availability.Interval] = []
            for row in outages.get(int(asset["id"]), []):
                if bool(row["planned"]) != planned:
                    continue
                start = parse_instant(str(row["starts_at"]))
                end = parse_instant(str(row["ends_at"])) if row["ends_at"] else spans[-1][1]
                clipped += [
                    (max(start, lo), min(end, hi))
                    for lo, hi in spans
                    if max(start, lo) < min(end, hi)
                ]
            down = availability.union_seconds(clipped)
            key = "planned_outage_seconds" if planned else "unplanned_outage_seconds"
            result[key] = int(result[key]) + down
            if not planned:
                weighted_down += int(asset["rated_power_w"]) * down
    denominator = total_rated * seconds
    result["measured_bp"] = ratio_bp(denominator - weighted_down, denominator)
    return result


def guarantee_entry(row: Row, measured: Payload, *, partial: bool, shared: bool) -> Payload:
    guaranteed = int(row["guaranteed_bp"])
    measured_bp = measured["measured_bp"]
    shortfall = max(0, guaranteed - int(measured_bp)) if measured_bp is not None else None
    cap = int(row["ld_cap_cents"]) if row["ld_cap_cents"] is not None else None
    credit = (
        guarantees.ld_for_shortfall(shortfall, int(row["ld_rate_cents_per_bp"]), cap)
        if shortfall is not None
        else 0
    )
    return {
        "guarantee": row["code"],
        "contractor": row["contractor_code"],
        "status": row["status"],
        "period_start": row["period_start"],
        "period_end": row["period_end"],
        **measured,
        "measured_percent": format_bp(measured_bp),
        "guaranteed_bp": guaranteed,
        "guaranteed_percent": format_bp(guaranteed),
        "shortfall_bp": shortfall,
        "breach": bool(shortfall),
        "partial_period": partial,
        "shared": shared,
        "ld_rate_cents_per_bp": int(row["ld_rate_cents_per_bp"]),
        "ld_cap_cents": cap,
        "credit_uncapped_cents": (
            shortfall * int(row["ld_rate_cents_per_bp"]) if shortfall is not None else None
        ),
        "credit_cents": credit,
        "credit_usd": format_cents(credit),
        "credit_capped": bool(
            cap is not None
            and shortfall is not None
            and credit < shortfall * int(row["ld_rate_cents_per_bp"])
        ),
        "settled_ld_cents": int(row["ld_cents"]) if row["ld_cents"] is not None else None,
    }


def response(rows: list[Row], window_end: date) -> tuple[Payload, list[Payload]]:
    """Ack/resolve attainment for complaints, judged at window end."""
    summary: Payload = {
        "complaints": len(rows),
        "rejected_complaints": sum(1 for r in rows if r["status"] == "rejected"),
        "open_complaints": sum(
            1 for r in rows if r["status"] in ("received", "acknowledged", "investigating")
        ),
    }
    breaches: list[Payload] = []
    for kind, due_key, done_key in (
        ("ack", "ack_due_on", "acknowledged_on"),
        ("resolve", "resolve_due_on", "resolved_on"),
    ):
        evaluated = on_time = pending = 0
        durations: list[int] = []
        worst_late = 0
        for row in rows:
            if row["status"] == "rejected":
                continue
            due = parse_day(str(row[due_key]))
            done = parse_day(str(row[done_key])) if row[done_key] else None
            inside = done if done is not None and done < window_end else None
            if inside is not None:
                durations.append((inside - parse_day(str(row["received_on"]))).days)
            if inside is None and due >= window_end:
                pending += 1
                continue
            evaluated += 1
            if inside is not None and inside <= due:
                on_time += 1
                continue
            days_late = (inside - due).days if inside is not None else (window_end - due).days
            worst_late = max(worst_late, days_late)
            breaches.append(
                {
                    "type": kind,
                    "complaint": row["code"],
                    "site": row["site_code"],
                    "severity": row["severity"],
                    "received_on": row["received_on"],
                    "due_on": row[due_key],
                    "actual_on": row[done_key] if inside is not None else None,
                    "days_late": days_late,
                }
            )
        summary.update(
            {
                f"{kind}_evaluated": evaluated,
                f"{kind}_on_time": on_time,
                f"{kind}_breaches": evaluated - on_time,
                f"{kind}_pending": pending,
                f"{kind}_attainment_bp": ratio_bp(on_time, evaluated),
                f"mean_days_to_{kind}": mean_int(durations),
                f"max_{kind}_days_late": worst_late,
            }
        )
    summary["response_breaches"] = int(summary["ack_breaches"]) + int(summary["resolve_breaches"])
    return summary, breaches
