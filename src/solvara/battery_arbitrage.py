"""Read-only battery arbitrage value: charge cost versus discharge revenue.

``battery health`` estimates state of health and ``battery adherence``
asks whether plans landed where scheduled; this report asks what the
dispatch was worth.  A completed charge plan buys its planned grid
energy (``energy_wh``) at the site's import tariff and a completed
discharge plan sells its planned grid energy at the site's export
tariff.  No metered dispatch energy is stored, so the value is the
tariff value of the dispatch as planned and completed, never a
settlement figure, and the final-SoC variance adherence reports is
not re-derived here.

Each plan window is cut at every tariff-validity boundary inside it
and each segment is priced at fixed plan power, so a tariff change
mid-window prices each side at its own rate.  Segment value is exact
integer arithmetic -- watt-seconds times micro-cents per kWh over
3.6e12 is cents -- summed unrounded over the plan and rounded half-up
to whole cents once per plan, so battery, site and fleet cents are
plain sums of plan cents and reconcile exactly.  A segment no tariff
covers, or more than one covers (validity overlap ``tariff add``
refuses, reachable only by direct database writes), is unpriced:
its energy is counted and named, never valued at a guessed or
arbitrarily chosen rate, and a battery whose completed plans are not
fully priced has an unknown net that warns rather than fails.

Round-trip efficiency is the window ratio of discharge grid energy
to charge grid energy.  It is a true cycle efficiency only when the
window's stored-energy balance is near zero; a window that ends
holding charged inventory (or draws down inventory charged earlier)
moves the ratio without any loss changing, so the stored balance is
reported beside it and the imbalance flagged rather than smoothed.
Equivalent full cycles discharge the nameplate capacity, as in
``battery soc``; net cents per cycle spreads the window net over
those cycles.  Exit 1 is reserved for a battery whose fully priced
completed net is negative -- exactly zero passes, and the fleet
aggregate cannot dilute a losing battery.  Scheduled plans are
priced the same way as a separate pipeline and never enter the
realised net or the gate; cancelled plans are counted, not priced.
"""

from __future__ import annotations

from datetime import datetime
from itertools import pairwise

from solvara.render import Payload
from solvara.store import Row
from solvara.timeutil import format_instant, parse_instant, period_seconds
from solvara.units import format_bp, format_kw, format_kwh, format_price_micro, half_up_div

DIRECTIONS = ("charge", "discharge")
TARIFF_KIND = {"charge": "import", "discharge": "export"}
# watt-seconds * micro-cents/kWh / _VALUE_DENOMINATOR = cents:
# ws/3.6e6 kWh at micro/1e6 cents per kWh.
_VALUE_DENOMINATOR = 3_600_000_000_000

Span = tuple[datetime, datetime | None, str, int]


def tariff_spans(rows: list[Row]) -> tuple[dict[tuple[str, str], list[Span]], list[str]]:
    """Validity spans keyed by (site, kind); invalid rows named, dropped."""
    spans: dict[tuple[str, str], list[Span]] = {}
    invalid: list[str] = []
    for row in rows:
        start = parse_instant(str(row["valid_from"]))
        end = parse_instant(str(row["valid_to"])) if row["valid_to"] else None
        if end is not None and end <= start:
            invalid.append(str(row["code"]))
            continue
        key = (str(row["site_code"]), str(row["kind"]))
        spans.setdefault(key, []).append(
            (start, end, str(row["code"]), int(row["price_micro_cents_per_kwh"]))
        )
    return spans, sorted(invalid)


def _segments(row: Row, spans: list[Span]) -> tuple[list[Payload], int, int, int, list[str]]:
    """Price one plan window segment by segment at fixed power.

    Returns (segments, exact value numerator, priced watt-seconds,
    unpriced watt-seconds, overlapping tariff codes).  Adjacent
    segments under one tariff merge, so a boundary that changes
    nothing does not fragment the audit trail.
    """
    start = parse_instant(str(row["starts_at"]))
    end = parse_instant(str(row["ends_at"]))
    power_w = int(row["power_w"])
    points = {start, end}
    for span_start, span_end, _code, _price in spans:
        for bound in (span_start, span_end):
            if bound is not None and start < bound < end:
                points.add(bound)
    segments: list[Payload] = []
    numerator = priced_ws = unpriced_ws = 0
    overlapping: set[str] = set()
    for seg_start, seg_end in pairwise(sorted(points)):
        covering = [
            span
            for span in spans
            if span[0] <= seg_start and (span[1] is None or seg_start < span[1])
        ]
        seconds = period_seconds(seg_start, seg_end)
        watt_seconds = power_w * seconds
        if len(covering) == 1:
            _from, _to, code, price = covering[0]
            numerator += watt_seconds * price
            priced_ws += watt_seconds
            segment: Payload = {
                "tariff": code,
                "from": format_instant(seg_start),
                "to": format_instant(seg_end),
                "seconds": seconds,
                "watt_seconds": watt_seconds,
                "price_micro_cents_per_kwh": price,
                "price_usd_per_kwh": format_price_micro(price),
                "priced": True,
                "reason": None,
            }
        else:
            unpriced_ws += watt_seconds
            overlapping.update(span[2] for span in covering)
            segment = {
                "tariff": None,
                "from": format_instant(seg_start),
                "to": format_instant(seg_end),
                "seconds": seconds,
                "watt_seconds": watt_seconds,
                "price_micro_cents_per_kwh": None,
                "price_usd_per_kwh": None,
                "priced": False,
                "reason": "overlap" if covering else "no_tariff",
            }
        previous = segments[-1] if segments else None
        if (
            previous is not None
            and previous["tariff"] == segment["tariff"]
            and previous["reason"] == segment["reason"]
        ):
            previous["to"] = segment["to"]
            previous["seconds"] += seconds
            previous["watt_seconds"] += watt_seconds
        else:
            segments.append(segment)
    return segments, numerator, priced_ws, unpriced_ws, sorted(overlapping)


def plan_item(row: Row, spans: dict[tuple[str, str], list[Span]]) -> Payload:
    """One plan priced against its site tariff; cancelled unpriced.

    Keys starting ``_`` are exact intermediates for ``summarise``
    (the unrounded value numerator and watt-second splits) and are
    stripped before the report is returned.
    """
    direction = str(row["direction"])
    status = str(row["status"])
    energy_wh = int(row["energy_wh"])
    if status == "cancelled":
        segments: list[Payload] = []
        numerator = priced_ws = unpriced_ws = 0
        overlapping: list[str] = []
    else:
        kind_spans = spans.get((str(row["site_code"]), TARIFF_KIND[direction]), [])
        segments, numerator, priced_ws, unpriced_ws, overlapping = _segments(row, kind_spans)
    priced_cents = half_up_div(numerator, _VALUE_DENOMINATOR) if priced_ws else None
    signed = None
    if priced_cents is not None:
        signed = -priced_cents if direction == "charge" else priced_cents
    starts, ends = str(row["starts_at"]), str(row["ends_at"])
    return {
        "code": row["code"],
        "asset": row["asset_code"],
        "site": row["site_code"],
        "direction": direction,
        "status": status,
        "starts_at": starts,
        "ends_at": ends,
        "duration_seconds": period_seconds(parse_instant(starts), parse_instant(ends)),
        "power_w": int(row["power_w"]),
        "power_kw": format_kw(int(row["power_w"])),
        "efficiency_bp": int(row["efficiency_bp"]),
        "efficiency": format_bp(int(row["efficiency_bp"])),
        "capacity_wh": int(row["capacity_wh"]),
        "energy_wh": energy_wh,
        "energy_kwh": format_kwh(energy_wh),
        "stored_wh": int(row["stored_wh"]),
        "tariff_kind": TARIFF_KIND[direction],
        "segments": segments,
        "tariffs": sorted({str(s["tariff"]) for s in segments if s["tariff"]}),
        "overlapping_tariffs": overlapping,
        "priced_wh": half_up_div(priced_ws, 3600),
        "unpriced_wh": half_up_div(unpriced_ws, 3600),
        "fully_priced": status != "cancelled" and unpriced_ws == 0,
        "partially_priced": priced_ws > 0 and unpriced_ws > 0,
        "unpriced": status != "cancelled" and priced_ws == 0,
        "pricing": (
            "cancelled"
            if status == "cancelled"
            else "fully_priced"
            if unpriced_ws == 0
            else "partially_priced"
            if priced_ws
            else "unpriced"
        ),
        "average_price_micro_cents_per_kwh": (
            half_up_div(numerator, priced_ws) if priced_ws else None
        ),
        "average_price_usd_per_kwh": (
            format_price_micro(half_up_div(numerator, priced_ws)) if priced_ws else None
        ),
        "charge_cost_cents": priced_cents if direction == "charge" else 0,
        "discharge_revenue_cents": priced_cents if direction == "discharge" else 0,
        "net_cents": signed,
        "_numerator": numerator,
        "_priced_ws": priced_ws,
        "_unpriced_ws": unpriced_ws,
    }
