"""Read-only fleet forecast-accuracy report over whole UTC days.

Over ``[--from, --to]`` inclusive dates: forecasts fully inside score against
generation intervals ending in ``(valid_from, valid_to]``; estimated/reset/
spanning intervals and unmetered windows are partial. Error is actual minus
expected in exact Wh; ``weighted_abs_error_bp`` is the ``--max-error-bp`` gate.
Expected Wh is allocated across asset kinds holding generation meters, pro-rata
to rated watts, exact. Coverage is the union of forecast windows per site;
worst days group by window-start date. Four batched queries; nothing written.
"""

from __future__ import annotations

from bisect import bisect_right
from collections import defaultdict
from datetime import date, datetime, timedelta

from solvara.errors import NotFoundError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_bounds, day_start, format_instant, parse_instant
from solvara.units import format_bp, mean_int, optional_bp, ratio_bp, require_non_negative
from solvara.validate import optional_code, require_name

_SITES = "SELECT code FROM sites WHERE (? IS NULL OR code = ?) ORDER BY code"
_FORECASTS = (
    "SELECT f.code, f.source, f.status, f.revision, f.issued_at, f.valid_from, f.valid_to,"
    " f.expected_wh, s.code AS site_code FROM forecasts f JOIN sites s ON s.id = f.site_id"
    " WHERE (? IS NULL OR s.code = ?) AND f.valid_from >= ? AND f.valid_to <= ?"
    " AND (? IS NULL OR f.source = ?) AND (? = 1 OR f.status = 'active')"
    " ORDER BY s.code, f.valid_from, f.source, f.revision"
)
# LAG deltas in one pass (no per-meter query); intervals ending in (start, end].
_INTERVALS = (
    "SELECT * FROM (SELECT m.code AS m_code, s.code AS site_code,"
    " COALESCE(a.kind, 'unknown') AS asset_kind,"
    " m.multiplier, r.at, r.cumulative_wh, r.quality, r.is_reset, LAG(r.at) OVER w AS prev_at,"
    " LAG(r.cumulative_wh) OVER w AS prev_wh, LAG(r.quality) OVER w AS prev_quality"
    " FROM readings r JOIN meters m ON m.id = r.meter_id JOIN sites s ON s.id = m.site_id"
    " LEFT JOIN assets a ON a.id = m.asset_id WHERE m.kind = 'generation'"
    " AND (? IS NULL OR s.code = ?) WINDOW w AS (PARTITION BY m.id ORDER BY r.at))"
    " WHERE prev_at IS NOT NULL AND at > ? AND at <= ? ORDER BY site_code, at, m_code"
)
_CAPACITY = (
    "SELECT site_code, kind, SUM(rated) AS rated_w FROM (SELECT DISTINCT s.code AS site_code,"
    " a.id, a.kind, a.rated_power_w AS rated FROM meters m JOIN sites s ON s.id = m.site_id"
    " JOIN assets a ON a.id = m.asset_id WHERE m.kind = 'generation' AND (? IS NULL OR s.code = ?))"
    " GROUP BY site_code, kind ORDER BY site_code, kind"
)
_BUCKETS = (("<=6h", 0, 6), ("6-24h", 6, 24), ("24-72h", 24, 72), (">72h", 72, None))


def _agg(scores: list[Payload]) -> Payload:
    expected = sum(int(s["expected_wh"]) for s in scores)
    errors = [int(s["error_wh"]) for s in scores]
    abs_errors = [abs(e) for e in errors]
    weighted = ratio_bp(sum(abs_errors), expected)
    agg: Payload = {"forecasts": len(scores), "expected_wh": expected}
    agg.update(actual_wh=sum(int(s["actual_wh"]) for s in scores), error_wh=sum(errors))
    agg.update(abs_error_wh=sum(abs_errors), mean_abs_error_wh=mean_int(abs_errors))
    agg.update(bias_wh=mean_int(errors), bias_bp=ratio_bp(sum(errors), expected))
    bp = [abs(int(s["error_bp"])) for s in scores if s["error_bp"] is not None]
    agg.update(mean_abs_error_bp=mean_int(bp), weighted_abs_error_bp=weighted)
    agg.update(weighted_abs_error_percent=format_bp(weighted))
    agg.update(partial_forecasts=sum(1 for s in scores if s["partial"]))
    return agg


def _allocate(expected: int, weights: dict[str, int]) -> dict[str, int]:
    total = sum(weights.values())
    if not weights or total <= 0:
        return {"unmetered": expected}
    shares = {kind: divmod(expected * w, total) for kind, w in weights.items()}
    allocated = {kind: share[0] for kind, share in shares.items()}
    ranked = sorted(weights, key=lambda k: (-shares[k][1], k))
    for kind in ranked[: expected - sum(allocated.values())]:
        allocated[kind] += 1
    return allocated


def _union(spans: list[tuple[str, str]]) -> tuple[int, int]:
    covered, days = 0, set[int]()
    cur: tuple[datetime, datetime] | None = None
    for start_s, end_s in sorted(spans):
        start, end = parse_instant(start_s), parse_instant(end_s)
        if cur is None or start > cur[1]:
            covered += int((cur[1] - cur[0]).total_seconds()) if cur else 0
            cur = (start, end)
        else:
            cur = (cur[0], max(cur[1], end))
        last = (end - timedelta(seconds=1)).date()
        days.update(range(start.date().toordinal(), last.toordinal() + 1))
    covered += int((cur[1] - cur[0]).total_seconds()) if cur else 0
    return covered, len(days)


def _interval(row: Row) -> Payload:
    if row["is_reset"]:
        energy, partial = int(row["cumulative_wh"]) * int(row["multiplier"]), True
    else:
        energy = (int(row["cumulative_wh"]) - int(row["prev_wh"])) * int(row["multiplier"])
        partial = row["quality"] == "estimated" or row["prev_quality"] == "estimated"
    item: Payload = {"asset_kind": row["asset_kind"], "starts_at": row["prev_at"]}
    item.update(ends_at=row["at"], energy_wh=energy, partial=partial)
    return item


def _group(items: list[Payload], key: str) -> dict[str, list[Payload]]:
    grouped: dict[str, list[Payload]] = defaultdict(list)
    for item in items:
        grouped[str(item[key])[:10] if key == "valid_from" else str(item[key])].append(item)
    return grouped


def _rank_bp(day: Payload) -> int:
    weighted = day["weighted_abs_error_bp"]
    return int(weighted) if weighted is not None else 10**9 if day["abs_error_wh"] else -1


def _partial(matched: list[Payload], start: str) -> bool:
    return not matched or any(bool(i["partial"]) or str(i["starts_at"]) < start for i in matched)


def _score(row: Row, matched: list[Payload]) -> Payload:
    valid_from, valid_to = str(row["valid_from"]), str(row["valid_to"])
    expected, actual = int(row["expected_wh"]), sum(int(i["energy_wh"]) for i in matched)
    error, start, end = actual - expected, parse_instant(valid_from), parse_instant(valid_to)
    score: Payload = {"code": row["code"], "site": row["site_code"], "source": row["source"]}
    score.update(revision=row["revision"], status=row["status"], issued_at=row["issued_at"])
    score.update(valid_from=valid_from, valid_to=valid_to, expected_wh=expected)
    score.update(lead_seconds=int((start - parse_instant(str(row["issued_at"]))).total_seconds()))
    score.update(horizon_seconds=int((end - start).total_seconds()), intervals=len(matched))
    score.update(actual_wh=actual, error_wh=error, abs_error_wh=abs(error))
    score.update(error_bp=ratio_bp(error, expected) if expected else None)
    score.update(partial=_partial(matched, valid_from))
    return score


def forecast_accuracy_report(
    store: Store,
    *,
    from_day: date,
    to_day: date,
    site_code: str | None = None,
    source: str | None = None,
    include_superseded: bool = False,
    worst_days: int = 5,
    max_error_bp: int | None = None,
    min_coverage_bp: int | None = None,
) -> Payload:
    if to_day < from_day:
        raise ValidationError("accuracy period end must not precede its start", code="bad_period")
    if max_error_bp is not None:
        max_error_bp = require_non_negative(max_error_bp, "max_error_bp")
    min_coverage_bp = optional_bp(min_coverage_bp, "min_coverage_bp")
    if not 1 <= worst_days <= 366:
        raise ValidationError("worst_days must be 1..366", code="worst_days_out_of_range")
    site_code = optional_code(site_code, "site")
    source = require_name(source, "source", max_len=80) if source is not None else None
    start, end = day_start(from_day), day_bounds(to_day)[1]
    start_s, end_s = format_instant(start), format_instant(end)
    period_seconds = int((end - start).total_seconds())
    site_rows = store.fetch_all(_SITES, (site_code, site_code))
    if site_code is not None and not site_rows:
        raise NotFoundError(f"site {site_code} not found", code="site_not_found")
    rows = store.fetch_all(
        _FORECASTS,
        (site_code, site_code, start_s, end_s, source, source, 1 if include_superseded else 0),
    )
    weights: dict[str, dict[str, int]] = defaultdict(dict)
    for row in store.fetch_all(_CAPACITY, (site_code, site_code)):
        weights[str(row["site_code"])][str(row["kind"])] = int(row["rated_w"] or 0)
    intervals: dict[str, list[Payload]] = defaultdict(list)
    for row in store.fetch_all(_INTERVALS, (site_code, site_code, start_s, end_s)):
        intervals[str(row["site_code"])].append(_interval(row))
    ends = {site: [str(i["ends_at"]) for i in items] for site, items in intervals.items()}

    scores: list[Payload] = []
    kind_pairs: dict[str, list[Payload]] = defaultdict(list)
    for row in rows:
        site = str(row["site_code"])
        valid_from, valid_to = str(row["valid_from"]), str(row["valid_to"])
        items, site_ends = intervals.get(site, []), ends.get(site, [])
        matched = items[bisect_right(site_ends, valid_from) : bisect_right(site_ends, valid_to)]
        score = _score(row, matched)
        scores.append(score)
        allocated = _allocate(int(score["expected_wh"]), weights.get(site, {}))
        kind_items = _group(matched, "asset_kind")
        for kind in sorted(set(allocated) | set(kind_items)):
            kind_expected, mine = allocated.get(kind, 0), kind_items.get(kind, [])
            kind_actual = sum(int(i["energy_wh"]) for i in mine)
            kind_error = kind_actual - kind_expected
            pair: Payload = {"site": site, "code": row["code"], "expected_wh": kind_expected}
            pair.update(actual_wh=kind_actual, error_wh=kind_error, intervals=len(mine))
            pair.update(error_bp=ratio_bp(kind_error, kind_expected) if kind_expected else None)
            pair.update(partial=_partial(mine, valid_from))
            kind_pairs[kind].append(pair)

    site_scores = _group(scores, "site")
    by_site: list[Payload] = []
    total_covered = 0
    for row in site_rows:
        code, mine = str(row["code"]), site_scores.get(str(row["code"]), [])
        covered, days_covered = _union([(str(s["valid_from"]), str(s["valid_to"])) for s in mine])
        total_covered += covered
        coverage_bp = ratio_bp(covered, period_seconds)
        entry: Payload = {"site": code, **_agg(mine)}
        entry.update(sources=len({str(s["source"]) for s in mine}))
        entry.update(covered_seconds=covered, gap_seconds=period_seconds - covered)
        entry.update(coverage_bp=coverage_bp, coverage_percent=format_bp(coverage_bp))
        entry.update(days_covered=days_covered)
        entry.update(partial=bool(mine) and any(bool(s["partial"]) for s in mine))
        by_site.append(entry)
    total_actual = sum(int(s["actual_wh"]) for s in scores)
    by_kind: list[Payload] = []
    for kind in sorted(kind_pairs):
        pairs, agg = kind_pairs[kind], _agg(kind_pairs[kind])
        agg["expected_allocated_wh"] = agg.pop("expected_wh")
        agg["forecasts"] = len({str(p["code"]) for p in pairs})
        entry = {"asset_kind": kind, **agg, "pairs": len(pairs)}
        entry.update(sites=len({str(p["site"]) for p in pairs}))
        entry.update(intervals=sum(int(p["intervals"]) for p in pairs))
        entry.update(metered_capacity_w=sum(w.get(kind, 0) for w in weights.values()))
        entry.update(actual_share_bp=ratio_bp(int(agg["actual_wh"]), total_actual))
        by_kind.append(entry)
    day_scores = _group(scores, "valid_from")
    worst = [
        {"date": day, **_agg(mine), "sites": len({str(s["site"]) for s in mine})}
        for day, mine in day_scores.items()
    ]
    worst.sort(key=lambda d: (-_rank_bp(d), -int(d["abs_error_wh"]), str(d["date"])))
    worst = [{"rank": i + 1, **day} for i, day in enumerate(worst[:worst_days])]
    buckets: list[Payload] = []
    for label, lo, hi in _BUCKETS:
        mine = [s for s in scores if lo * 3600 < int(s["horizon_seconds"]) <= (hi or 10**9) * 3600]
        buckets.append({"bucket": label, **_agg(mine)})
    rollup = _agg(scores)
    coverage_bp = ratio_bp(total_covered, period_seconds * len(site_rows)) if site_rows else None
    leads = [int(s["lead_seconds"]) for s in scores]
    rollup.update(sites=len(site_rows), sources=len({s["source"] for s in scores}))
    rollup.update(sites_with_forecasts=len(site_scores))
    rollup.update(covered_site_seconds=total_covered, coverage_bp=coverage_bp)
    rollup.update(coverage_percent=format_bp(coverage_bp), mean_lead_seconds=mean_int(leads))
    rollup.update(mean_horizon_seconds=mean_int([int(s["horizon_seconds"]) for s in scores]))
    partial = not scores or any(bool(s["partial"]) for s in scores)
    weighted = rollup["weighted_abs_error_bp"]
    error_breached = max_error_bp is not None and (
        (weighted is not None and int(weighted) > max_error_bp)
        or (weighted is None and int(rollup["abs_error_wh"]) > 0)
    )
    coverage_breached = min_coverage_bp is not None and (
        coverage_bp is None or coverage_bp < min_coverage_bp
    )
    report: Payload = {"from_date": from_day.isoformat(), "to_date": to_day.isoformat()}
    report.update(**{"from": start_s, "to": end_s}, period_days=(to_day - from_day).days + 1)
    report.update(site=site_code, source=source, include_superseded=include_superseded)
    report.update(max_error_bp=max_error_bp, min_coverage_bp=min_coverage_bp)
    report.update(worst_days_limit=worst_days, rollup=rollup, by_site=by_site)
    report.update(by_asset_kind=by_kind, worst_days=worst, horizon_buckets=buckets)
    report.update(scores=scores, partial=partial, error_breached=error_breached)
    report.update(coverage_breached=coverage_breached)
    report.update(attention_required=partial or error_breached or coverage_breached)
    return report
