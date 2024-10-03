"""Read-only curtailment loss report over a half-open window.

Active curtailments clipped to ``[from, to)`` are swept per site, each
segment binding at the lowest active limit so overlaps never double-count.
Curtailed energy is the ``estimate`` upper bound attributed to the binding
event, grouped by site/cause; value uses the export tariff on each segment.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from itertools import pairwise
from typing import Any, cast

from solvara import validate
from solvara.outage_reliability import parse_bound
from solvara.render import Payload
from solvara.sites import site_filter_params
from solvara.store import Row, Store
from solvara.timeutil import format_instant, parse_instant, window_stamps
from solvara.units import format_bp, format_kwh, half_up_div, optional_bp, ratio_bp

_SITES_SQL = (
    "SELECT s.code, s.status, COALESCE(SUM(CASE WHEN a.status = 'operating'"
    " THEN a.rated_power_w ELSE 0 END), 0) AS operating_w FROM sites s"
    " LEFT JOIN assets a ON a.site_id = s.id WHERE (? IS NULL OR s.code = ?)"
    " GROUP BY s.id ORDER BY s.code"
)
_EVENTS_SQL = (
    "SELECT c.code, c.starts_at, c.ends_at, c.limit_w, c.reason, c.status,"
    " s.code AS site_code FROM curtailments c JOIN sites s ON s.id = c.site_id"
    " WHERE (? IS NULL OR s.code = ?) AND c.starts_at < ? AND c.ends_at > ?"
    " ORDER BY s.code, c.starts_at, c.code"
)
_TARIFFS_SQL = (
    "SELECT t.code, t.price_micro_cents_per_kwh, t.valid_from, t.valid_to,"
    " s.code AS site_code FROM tariffs t JOIN sites s ON s.id = t.site_id"
    " WHERE (? IS NULL OR s.code = ?) AND t.kind = 'export' AND t.valid_from < ?"
    " AND (t.valid_to IS NULL OR t.valid_to > ?) ORDER BY s.code, t.valid_from, t.code"
)


Bucket = dict[str, int]
Span = tuple[datetime, datetime, str, int]


def _over(loss_bp: int | None, max_loss_bp: int | None) -> bool:
    return max_loss_bp is not None and loss_bp is not None and loss_bp > max_loss_bp


def _present(bucket: Bucket, potential_wh: int | None) -> Payload:
    curtailed = half_up_div(bucket["watt_seconds"], 3600)
    payload: Payload = dict(
        event_count=bucket["events"],
        curtailed_wh=curtailed,
        curtailed_kwh=format_kwh(curtailed),
        estimated_value_cents=bucket["value_cents"],
        unpriced_wh=half_up_div(bucket["unpriced_ws"], 3600),
        loss_seconds=bucket["loss_seconds"],
    )
    if potential_wh is not None:
        loss_bp = ratio_bp(curtailed, potential_wh)
        payload.update(
            potential_wh=potential_wh,
            loss_bp=loss_bp,
            loss_percent=format_bp(loss_bp),
        )
    return payload


def _tariff_segments(
    rows: list[Row], start: datetime, end: datetime
) -> tuple[list[Span], list[str]]:
    spans: list[Span] = []
    invalid: list[str] = []
    for row in rows:
        valid_from = parse_instant(str(row["valid_from"]))
        valid_to = parse_instant(str(row["valid_to"])) if row["valid_to"] else end
        if row["valid_to"] and valid_to <= valid_from:
            invalid.append(str(row["code"]))
            continue
        clipped = (max(valid_from, start), min(valid_to, end))
        if clipped[0] < clipped[1]:
            spans.append((*clipped, str(row["code"]), int(row["price_micro_cents_per_kwh"])))
    return spans, invalid


def curtailment_loss_report(
    store: Store,
    *,
    start_text: str,
    end_text: str,
    site_code: str | None = None,
    max_loss_bp: int | None = None,
    top: int = 10,
) -> Payload:
    start, end = parse_bound(start_text, "from"), parse_bound(end_text, "to")
    start_stamp, end_stamp = window_stamps(start, end, "curtailment loss period")
    max_loss_bp = optional_bp(max_loss_bp, "max_loss_bp")
    validate.require_range("curtailment_loss", "top", top, 1, 100)
    site_params = site_filter_params(store, site_code)
    sites = store.fetch_all(_SITES_SQL, tuple(site_params))
    events = store.fetch_all(_EVENTS_SQL, (*site_params, end_stamp, start_stamp))
    tariffs = store.fetch_all(_TARIFFS_SQL, (*site_params, end_stamp, start_stamp))
    window_seconds = int((end - start).total_seconds())
    operating = {str(row["code"]): int(row["operating_w"]) for row in sites}
    tariff_spans: dict[str, list[Span]] = {}
    invalid_tariffs: list[str] = []
    for code in operating:
        spans, invalid = _tariff_segments(
            [row for row in tariffs if row["site_code"] == code], start, end
        )
        tariff_spans[code] = spans
        invalid_tariffs.extend(invalid)
    by_site: dict[str, Bucket] = {code: defaultdict(int) for code in operating}
    by_cause: dict[str, Bucket] = defaultdict(lambda: defaultdict(int))
    by_site_cause: dict[tuple[str, str], Bucket] = defaultdict(lambda: defaultdict(int))
    event_rows: list[dict[str, Any]] = []
    overlap_tariffs: set[str] = set()
    cancelled = 0
    active_by_site: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in events:
        if row["status"] != "active":
            cancelled += 1
            continue
        clipped = (
            max(parse_instant(str(row["starts_at"])), start),
            min(parse_instant(str(row["ends_at"])), end),
        )
        event: dict[str, Any] = dict(
            code=str(row["code"]),
            site=str(row["site_code"]),
            cause=" ".join(str(row["reason"] or "").split()).casefold() or "unspecified",
            clipped=clipped,
            limit_w=int(row["limit_w"]),
            bucket=defaultdict(int),
        )
        active_by_site[event["site"]].append(event)
        event_rows.append(event)
    for code, site_events in active_by_site.items():
        points = {start, end}
        for event in site_events:
            points.update(event["clipped"])
            by_site[code]["events"] += 1
            by_cause[event["cause"]]["events"] += 1
            by_site_cause[(code, event["cause"])]["events"] += 1
        for span in tariff_spans[code]:
            points.update(span[:2])
        for seg_start, seg_end in pairwise(sorted(points)):
            covering = [e for e in site_events if e["clipped"][0] <= seg_start < e["clipped"][1]]
            if not covering:
                continue
            binding = min(covering, key=lambda e: (e["limit_w"], e["clipped"][0], e["code"]))
            excess_w = max(0, operating[code] - binding["limit_w"])
            if not excess_w:
                continue
            seconds = int((seg_end - seg_start).total_seconds())
            watt_seconds = excess_w * seconds
            prices = [s for s in tariff_spans[code] if s[0] <= seg_start < s[1]]
            if len(prices) == 1:
                # ws/3600 Wh at micro-cents/kWh: ws*micro / 3.6e12 cents.
                value = half_up_div(watt_seconds * prices[0][3], 3_600_000_000_000)
                unpriced_ws = 0
            else:
                value, unpriced_ws = 0, watt_seconds
                overlap_tariffs.update(span[2] for span in prices)
            targets = (
                by_site[code],
                by_cause[binding["cause"]],
                by_site_cause[(code, binding["cause"])],
                binding["bucket"],
            )
            delta = dict(
                watt_seconds=watt_seconds,
                value_cents=value,
                unpriced_ws=unpriced_ws,
                loss_seconds=seconds,
            )
            for bucket in targets:
                for key, amount in delta.items():
                    bucket[key] += amount
    site_payloads: list[Payload] = []
    for row in sites:
        code = str(row["code"])
        potential = half_up_div(operating[code] * window_seconds, 3600)
        entry: Payload = {"site": code, "status": row["status"]}
        entry.update(operating_rated_w=operating[code], **_present(by_site[code], potential))
        window_potential = half_up_div(operating[code] * by_site[code]["loss_seconds"], 3600)
        entry["window_potential_wh"] = window_potential
        entry["window_loss_bp"] = ratio_bp(int(entry["curtailed_wh"]), window_potential)
        entry["over_max_loss"] = _over(cast("int | None", entry["loss_bp"]), max_loss_bp)
        site_payloads.append(entry)
    site_payloads.sort(key=lambda e: (-int(e["curtailed_wh"]), str(e["site"])))
    ranked = sorted(by_cause.items(), key=lambda i: (-i[1]["watt_seconds"], i[0]))
    cause_payloads = [{"cause": c, **_present(b, None)} for c, b in ranked]
    ranked_sc = sorted(by_site_cause.items(), key=lambda i: (-i[1]["watt_seconds"], i[0]))
    site_cause_payloads = [{"site": s, "cause": c, **_present(b, None)} for (s, c), b in ranked_sc]
    longest: list[Payload] = []
    for event in event_rows:
        window_span: tuple[datetime, datetime] = event["clipped"]
        bkt: Bucket = event["bucket"]
        longest.append(
            dict(
                curtailment=event["code"],
                site=event["site"],
                cause=event["cause"],
                clipped_from=format_instant(window_span[0]),
                clipped_to=format_instant(window_span[1]),
                duration_seconds=int((window_span[1] - window_span[0]).total_seconds()),
                limit_w=event["limit_w"],
                operating_rated_w=operating[event["site"]],
                excess_w=max(0, operating[event["site"]] - event["limit_w"]),
                attributed_curtailed_wh=half_up_div(bkt["watt_seconds"], 3600),
                attributed_value_cents=bkt["value_cents"],
                unpriced_wh=half_up_div(bkt["unpriced_ws"], 3600),
                binding_seconds=bkt["loss_seconds"],
            )
        )
    longest.sort(
        key=lambda e: (
            -int(e["duration_seconds"]),
            -int(e["attributed_curtailed_wh"]),
            str(e["clipped_from"]),
            str(e["curtailment"]),
        )
    )
    total_bucket: Bucket = defaultdict(int)
    for bucket in by_site.values():
        for key, value in bucket.items():
            total_bucket[key] += value
    total_potential = sum(int(entry["potential_wh"]) for entry in site_payloads)
    rollup = _present(total_bucket, total_potential)
    window_potential = sum(int(entry["window_potential_wh"]) for entry in site_payloads)
    rollup.update(
        site_count=len(site_payloads),
        cancelled_count=cancelled,
        window_potential_wh=window_potential,
        window_loss_bp=ratio_bp(int(rollup["curtailed_wh"]), window_potential),
    )
    return dict(
        **{"from": start_stamp, "to": end_stamp},
        site=site_code,
        estimate=True,
        max_loss_bp=max_loss_bp,
        attention_required=_over(cast("int | None", rollup["loss_bp"]), max_loss_bp),
        sites_over_max_loss=[str(e["site"]) for e in site_payloads if e["over_max_loss"]],
        invalid_tariffs=sorted(invalid_tariffs),
        overlapping_tariffs=sorted(overlap_tariffs),
        rollup=rollup,
        by_site=site_payloads,
        by_cause=cause_payloads,
        by_site_cause=site_cause_payloads,
        longest_events=longest[:top],
    )
