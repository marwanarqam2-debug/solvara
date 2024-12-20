"""Read-only revenue quality: realised price and tariff capture.

``settlement variance`` reconciles settled cents against metering and
invoices, and ``tariff coverage`` asks whether a tariff exists; neither
asks what price the fleet actually realised. This report does, over
settlements wholly contained in ``[from, to)`` (dates are midnight
UTC, instants also parse) so adjacent windows never double-count a
period: finalized only unless ``include_draft``, void always excluded
and counted, excluded drafts counted with their net.

Per site/kind, settlement lines give energy, cents and the realised
price (exact cents/kWh plus micro-cents/kWh). Capture compares it
with the time-weighted tariff benchmark over the window -- exporting
only in cheap hours captures less than the tariff average -- from
validity clipped to the window; seconds covered by no tariff or by
several overlapping tariffs are excluded and reported, never guessed.
The energy-weighted applied price and per-line recomputation sit
alongside, so an edited line amount is a mismatch, not poor capture.
Tariffs cannot be negative (``tariff add`` and the schema refuse it)
but settlement lines carry no such check, so negative-price and
zero-price exposure is reported per site/kind and named line by line.
``attention_required`` (CLI exit 1) is any capture strictly below
``min_capture_bp``; exactly at it passes, and a kind with no energy
or no positive benchmark has no capture to judge. Three queries.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime
from itertools import pairwise

from solvara import settlements, validate
from solvara.outage_reliability import parse_bound
from solvara.render import Payload
from solvara.revenue_quality_payloads import (
    Bench,
    Members,
    kind_entry,
    rollup_payload,
    site_entries,
)
from solvara.sites import require_site_filter
from solvara.store import Row, Store
from solvara.timeutil import format_instant, parse_instant, window_stamps
from solvara.units import energy_value_cents, format_bp, require_threshold_bp

DEFAULT_MIN_CAPTURE_BP = 8000
_LINES_SQL = (
    "SELECT settlements.code AS settlement, settlements.status, settlements.partial,"
    " settlements.period_start, settlements.period_end, settlements.net_cents,"
    " sites.code AS site_code, settlement_lines.tariff_code, settlement_lines.kind,"
    " settlement_lines.energy_wh, settlement_lines.price_micro_cents_per_kwh,"
    " settlement_lines.amount_cents FROM settlements"
    " JOIN sites ON sites.id = settlements.site_id"
    " LEFT JOIN settlement_lines ON settlement_lines.settlement_id = settlements.id"
    " AND (? IS NULL OR settlement_lines.kind = ?)"
    " WHERE settlements.period_start >= ? AND settlements.period_end <= ?"
    " AND (? IS NULL OR sites.code = ?)"
    " ORDER BY sites.code, settlements.period_start, settlements.code,"
    " settlement_lines.kind, settlement_lines.tariff_code"
)
_TARIFFS_SQL = (
    "SELECT tariffs.code, tariffs.kind, tariffs.price_micro_cents_per_kwh,"
    " tariffs.valid_from, tariffs.valid_to, sites.code AS site_code FROM tariffs"
    " JOIN sites ON sites.id = tariffs.site_id"
    " WHERE (? IS NULL OR sites.code = ?) AND (? IS NULL OR tariffs.kind = ?)"
    " ORDER BY sites.code, tariffs.kind, tariffs.valid_from, tariffs.code"
)
_SITES_SQL = "SELECT code, status FROM sites WHERE (? IS NULL OR code = ?) ORDER BY code"


def _benchmark(rows: list[Row], start: datetime, end: datetime) -> Bench:
    """(price-second sum, covered s, overlap s, invalid codes) in window.

    Elementary spans between clipped validity bounds have a constant
    covering set; only singly-covered spans feed the benchmark.
    """
    segments: list[tuple[datetime, datetime, int]] = []
    invalid: list[str] = []
    for row in rows:
        valid_from = parse_instant(str(row["valid_from"]))
        valid_to = parse_instant(str(row["valid_to"])) if row["valid_to"] else None
        if valid_to is not None and valid_to <= valid_from:
            invalid.append(str(row["code"]))
            continue
        seg = (max(start, valid_from), min(end, valid_to or end))
        if seg[0] < seg[1]:
            segments.append((seg[0], seg[1], int(row["price_micro_cents_per_kwh"])))
    points = sorted({start, end, *(b for seg in segments for b in seg[:2])})
    weighted = covered = overlap = 0
    for span in pairwise(points):
        prices = [p for s, e, p in segments if s <= span[0] and e >= span[1]]
        seconds = int((span[1] - span[0]).total_seconds())
        if len(prices) == 1:
            weighted, covered = weighted + prices[0] * seconds, covered + seconds
        elif len(prices) > 1:
            overlap += seconds
    return weighted, covered, overlap, invalid


def revenue_quality(
    store: Store,
    *,
    start_text: str,
    end_text: str,
    site_code: str | None = None,
    kind: str | None = None,
    include_draft: bool = False,
    min_capture_bp: int = DEFAULT_MIN_CAPTURE_BP,
    top: int = 10,
) -> Payload:
    start, end = parse_bound(start_text, "from"), parse_bound(end_text, "to")
    window_stamps(start, end)
    site_code = validate.optional_code(site_code, "site")
    kind = validate.optional_choice(kind, settlements.TARIFF_KINDS, "kind")
    min_capture_bp = require_threshold_bp(min_capture_bp, "min_capture_bp")
    validate.require_range("revenue_quality", "top", top, 1, 100)
    require_site_filter(store, site_code)
    site_rows = store.fetch_all(_SITES_SQL, (site_code, site_code))
    bounds = (format_instant(start), format_instant(end))
    line_rows = store.fetch_all(_LINES_SQL, (kind, kind, *bounds, site_code, site_code))
    tariff_rows = store.fetch_all(_TARIFFS_SQL, (site_code, site_code, kind, kind))
    window_seconds = int((end - start).total_seconds())
    tariffs_by_key: dict[tuple[str, str], list[Row]] = defaultdict(list)
    for row in tariff_rows:
        tariffs_by_key[(str(row["site_code"]), str(row["kind"]))].append(row)
    benchmarks = {k: _benchmark(rows, start, end) for k, rows in tariffs_by_key.items()}
    counts: dict[tuple[str, str], Counter[str]] = defaultdict(Counter)
    members: dict[tuple[str, str], Members] = defaultdict(lambda: (set(), set(), set()))
    seen: dict[str, Row] = {}
    included: set[str] = set()
    negative_lines: list[Payload] = []
    for row in line_rows:
        code, status = str(row["settlement"]), str(row["status"])
        seen.setdefault(code, row)
        if status == "void" or (status == "draft" and not include_draft):
            continue
        included.add(code)
        if row["kind"] is None:
            continue
        key = (str(row["site_code"]), str(row["kind"]))
        bucket, member = counts[key], members[key]
        energy, amount = int(row["energy_wh"]), int(row["amount_cents"])
        price = int(row["price_micro_cents_per_kwh"])
        member[0].add(code)
        member[2].add(str(row["tariff_code"]))
        if row["partial"]:
            member[1].add(code)
        bucket.update(line_count=1, energy_wh=energy, amount_cents=amount)
        bucket["expected_numerator"] += energy * price
        expected = energy_value_cents(energy, price)
        if amount != expected:
            bucket.update(mismatched_line_count=1, mismatched_delta_cents=amount - expected)
        prefix = "negative_price" if price < 0 else "zero_price" if price == 0 else None
        if prefix:
            bucket.update({f"{prefix}_line_count": 1, f"{prefix}_energy_wh": energy})
            bucket.update({f"{prefix}_amount_cents": amount})
        if price < 0:
            line: Payload = {"settlement": code, "site": key[0], "kind": key[1]}
            line.update(tariff=row["tariff_code"], energy_wh=energy, amount_cents=amount)
            line.update(price_micro_cents_per_kwh=price, period_start=row["period_start"])
            line.update(period_end=row["period_end"])
            negative_lines.append(line)
        bucket.update(negative_amount_line_count=int(amount < 0))
        bucket.update(zero_energy_line_count=int(energy == 0))
        bucket.update(negative_energy_line_count=int(energy < 0))
    by_site_kind = [
        kind_entry(
            k,
            counts[k],
            members[k],
            benchmarks.get(k, (0, 0, 0, [])),
            window_seconds,
            min_capture_bp,
        )
        for k in sorted(counts)
    ]
    below = [e for e in by_site_kind if e["below_min_capture"]]
    negative_lines.sort(key=lambda e: (int(e["amount_cents"]), str(e["settlement"])))
    by_site = site_entries(by_site_kind, site_rows, seen, included)
    rollup = rollup_payload(
        by_site_kind,
        site_rows,
        seen,
        included,
        include_draft,
        len(below),
        len(negative_lines),
    )
    report: Payload = {"from": bounds[0], "to": bounds[1], "window_seconds": window_seconds}
    report.update(site_filter=site_code, kind_filter=kind, include_draft=include_draft)
    report.update(min_capture_bp=min_capture_bp, min_capture_percent=format_bp(min_capture_bp))
    report.update(attention_required=bool(below))
    report.update(
        below_min_capture=[
            {"site": e["site"], "kind": e["kind"], "capture_bp": e["capture_bp"]} for e in below
        ]
    )
    report.update(invalid_tariffs=sorted(c for b in benchmarks.values() for c in b[3]))
    report.update(rollup=rollup, by_site_kind=by_site_kind, by_site=by_site)
    report.update(negative_price_lines=negative_lines[:top])
    return report
