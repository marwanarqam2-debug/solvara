"""Read-only tariff coverage report over a half-open window.

Settlement pricing prices each export/import meter interval at the tariff
for that meter's site and kind valid at the interval end, refusing when
none covers it. Over ``[from, to)`` (dates are midnight UTC, instants
also parse) this asks whether every priced meter has an effective tariff
for the whole time it demands one. Only export/import meters demand a
tariff; retired meters demand nothing unless ``include_retired``, and a
meter demands nothing before its ``installed_on`` day (the ``meter
quality`` clipping), one installed at/after the end being excluded and
counted. Validity is half-open, null ``valid_to`` open-ended, as
settlement lookup reads it. ``tariff add`` refuses overlaps, but imported
or edited rows can overlap (lookup would pick arbitrarily) or be invalid
(``valid_to`` not after ``valid_from``); both are reported, never counted
as coverage. Coverage bp is time-weighted; ``attention_required`` (CLI
exit 1) is any uncovered meter or overlap. Three batched queries feed it.
"""

from __future__ import annotations

from datetime import datetime
from itertools import pairwise

from solvara import settlements, validate
from solvara.outage_reliability import parse_bound
from solvara.render import Payload
from solvara.sites import require_site_filter
from solvara.store import Row, Store
from solvara.timeutil import day_start, format_instant, parse_day, parse_instant, window_stamps
from solvara.units import format_bp, ratio_bp

Span = tuple[datetime, datetime]
Segment = tuple[datetime, datetime, str]  # clipped tariff validity plus its code

_METERS_SQL = (
    "SELECT meters.code, meters.kind, meters.status, meters.installed_on,"
    " sites.code AS site_code, sites.status AS site_status FROM meters"
    " JOIN sites ON sites.id = meters.site_id"
    " WHERE (? IS NULL OR sites.code = ?) AND meters.kind IN ('export', 'import')"
    " AND (? IS NULL OR meters.kind = ?)"
    " ORDER BY sites.code, meters.kind, meters.code"
)
_TARIFFS_SQL = (
    "SELECT tariffs.code, tariffs.kind, tariffs.price_micro_cents_per_kwh,"
    " tariffs.valid_from, tariffs.valid_to, sites.code AS site_code FROM tariffs"
    " JOIN sites ON sites.id = tariffs.site_id"
    " WHERE (? IS NULL OR sites.code = ?) AND (? IS NULL OR tariffs.kind = ?)"
    " ORDER BY sites.code, tariffs.kind, tariffs.valid_from, tariffs.code"
)
_SITES_SQL = "SELECT code, status FROM sites WHERE (? IS NULL OR code = ?) ORDER BY code"


def _seconds(span: Span) -> int:
    return int((span[1] - span[0]).total_seconds())


def _span_payload(span: Span, **extra: object) -> Payload:
    seconds = _seconds(span)
    payload: Payload = {"starts_at": format_instant(span[0]), "ends_at": format_instant(span[1])}
    payload.update(seconds=seconds, hours=round(seconds / 3600, 2), **extra)
    return payload


def _sweep(
    segments: list[Segment], start: datetime, end: datetime
) -> tuple[list[Span], list[tuple[Span, tuple[str, ...]]], int]:
    """Gaps, overlap spans with their tariff codes, and covered seconds.

    Every segment bound is a sweep point, so each elementary span has
    a constant set of covering tariffs; adjacent spans of one class
    (and, for overlaps, one code set) merge into maximal spans.
    """
    points = sorted({start, end, *(bound for seg in segments for bound in seg[:2])})
    gaps: list[Span] = []
    overlaps: list[tuple[Span, tuple[str, ...]]] = []
    covered = 0
    for span in pairwise(points):
        codes = tuple(
            sorted(
                code
                for seg_start, seg_end, code in segments
                if seg_start <= span[0] and seg_end >= span[1]
            )
        )
        if codes:
            covered += _seconds(span)
        if not codes:
            if gaps and gaps[-1][1] == span[0]:
                gaps[-1] = (gaps[-1][0], span[1])
            else:
                gaps.append(span)
        elif len(codes) > 1:
            if overlaps and overlaps[-1][0][1] == span[0] and overlaps[-1][1] == codes:
                overlaps[-1] = ((overlaps[-1][0][0], span[1]), codes)
            else:
                overlaps.append((span, codes))
    return gaps, overlaps, covered


def _intersect(spans: list[Span], start: datetime, end: datetime) -> list[Span]:
    clipped = [(max(s, start), min(e, end)) for s, e in spans]
    return [span for span in clipped if span[0] < span[1]]


def _tariff_entry(row: Row, segment: Segment | None) -> Payload:
    entry: Payload = {"code": row["code"], "kind": row["kind"]}
    entry.update(
        price_micro_cents_per_kwh=row["price_micro_cents_per_kwh"],
        valid_from=row["valid_from"],
        valid_to=row["valid_to"],
        open_ended=row["valid_to"] is None,
    )
    if segment is not None:
        entry.update(clipped_from=format_instant(segment[0]), clipped_to=format_instant(segment[1]))
    return entry


def _neighbour(
    rows: list[Row], *, before: datetime | None, after: datetime | None
) -> Payload | None:
    """Nearest tariff ending at/before ``before`` or starting at/after ``after``."""
    if before is not None:
        ended = [r for r in rows if r["valid_to"] and parse_instant(str(r["valid_to"])) <= before]
        pick = max(ended, key=lambda r: (str(r["valid_to"]), str(r["code"]))) if ended else None
    elif after is not None:
        upcoming = [r for r in rows if parse_instant(str(r["valid_from"])) >= after]
        pick = (
            min(upcoming, key=lambda r: (str(r["valid_from"]), str(r["code"])))
            if upcoming
            else None
        )
    else:
        pick = None
    return _tariff_entry(pick, None) if pick is not None else None


def _meter_entry(
    row: Row,
    effective: datetime,
    end: datetime,
    gaps: list[Span],
    overlap_spans: list[Span],
    segments: list[Segment],
) -> Payload:
    demanded = _seconds((effective, end))
    own_gaps = _intersect(gaps, effective, end)
    uncovered = sum(_seconds(span) for span in own_gaps)
    covering = [
        code for seg_start, seg_end, code in segments if seg_start < end and seg_end > effective
    ]
    flags = ["uncovered"] if uncovered else []
    flags += ["partial_coverage"] if 0 < uncovered < demanded else []
    flags += [] if covering else ["no_tariff"]
    flags += ["overlap"] if _intersect(overlap_spans, effective, end) else []
    entry: Payload = {"meter": row["code"], "site": row["site_code"], "kind": row["kind"]}
    entry.update(
        status=row["status"],
        installed_on=row["installed_on"],
        effective_from=format_instant(effective),
        demanded_seconds=demanded,
        covered_seconds=demanded - uncovered,
        uncovered_seconds=uncovered,
        coverage_bp=ratio_bp(demanded - uncovered, demanded),
        fully_covered=not uncovered,
        uncovered=bool(uncovered),
    )
    entry.update(
        tariffs=sorted(covering), flags=flags, gaps=[_span_payload(span) for span in own_gaps]
    )
    return entry


def tariff_coverage(
    store: Store,
    *,
    start_text: str,
    end_text: str,
    site_code: str | None = None,
    kind: str | None = None,
    include_retired: bool = False,
) -> Payload:
    start, end = parse_bound(start_text, "from"), parse_bound(end_text, "to")
    window_stamps(start, end)
    site_code = validate.optional_code(site_code, "site")
    kind = validate.optional_choice(kind, settlements.TARIFF_KINDS, "kind")
    require_site_filter(store, site_code)
    scope = (site_code, site_code, kind, kind)
    site_rows = store.fetch_all(_SITES_SQL, scope[:2])
    meter_rows = store.fetch_all(_METERS_SQL, scope)
    tariff_rows = store.fetch_all(_TARIFFS_SQL, scope)

    demanded: dict[tuple[str, str], list[tuple[Row, datetime]]] = {}
    excluded_retired = excluded_future = 0
    for row in meter_rows:
        if row["status"] == "retired" and not include_retired:
            excluded_retired += 1
            continue
        installed = row["installed_on"]
        effective = max(start, day_start(parse_day(str(installed)))) if installed else start
        if effective >= end:
            excluded_future += 1
            continue
        demanded.setdefault((str(row["site_code"]), str(row["kind"])), []).append((row, effective))

    tariffs_by_key: dict[tuple[str, str], list[Row]] = {}
    invalid: list[str] = []
    for row in tariff_rows:
        valid_to = row["valid_to"]
        if valid_to and parse_instant(str(valid_to)) <= parse_instant(str(row["valid_from"])):
            invalid.append(str(row["code"]))
            continue
        tariffs_by_key.setdefault((str(row["site_code"]), str(row["kind"])), []).append(row)
    orphans = sorted(
        str(row["code"])
        for key, rows in tariffs_by_key.items()
        if key not in demanded
        for row in rows
    )

    meters: list[Payload] = []
    by_site_kind: list[Payload] = []
    flat_gaps: list[Payload] = []
    flat_overlaps: list[Payload] = []
    window_seconds = _seconds((start, end))
    for (site, meter_kind), members in sorted(demanded.items()):
        rows = tariffs_by_key.get((site, meter_kind), [])
        segments: list[Segment] = []
        in_window: list[Payload] = []
        for row in rows:
            seg_start = max(start, parse_instant(str(row["valid_from"])))
            seg_end = end if not row["valid_to"] else min(end, parse_instant(str(row["valid_to"])))
            if seg_start < seg_end:
                segment = (seg_start, seg_end, str(row["code"]))
                segments.append(segment)
                in_window.append(_tariff_entry(row, segment))
        gaps, overlaps, covered = _sweep(segments, start, end)
        overlap_spans = [span for span, _ in overlaps]
        entries = [
            _meter_entry(row, eff, end, gaps, overlap_spans, segments) for row, eff in members
        ]
        meters.extend(entries)
        uncovered_meters = [str(e["meter"]) for e in entries if e["uncovered"]]
        group: Payload = {"site": site, "site_status": members[0][0]["site_status"]}
        group.update(
            kind=meter_kind,
            meters=[str(e["meter"]) for e in entries],
            meter_count=len(entries),
            uncovered_meters=uncovered_meters,
            covered_meter_count=len(entries) - len(uncovered_meters),
        )
        group.update(covered_seconds=covered, uncovered_seconds=window_seconds - covered)
        group.update(coverage_bp=ratio_bp(covered, window_seconds))
        group.update(fully_covered=covered == window_seconds and not overlaps)
        group.update(
            tariffs=in_window,
            tariff_count=len(in_window),
            gaps=[_span_payload(span) for span in gaps],
        )
        group.update(
            overlaps=[_span_payload(span, tariffs=list(codes)) for span, codes in overlaps]
        )
        group.update(
            previous_tariff=_neighbour(rows, before=start, after=None),
            next_tariff=_neighbour(rows, before=None, after=end),
        )
        by_site_kind.append(group)
        for span in gaps:
            affected = [str(row["code"]) for row, eff in members if eff < span[1]]
            flat_gaps.append(
                {"site": site, "kind": meter_kind, **_span_payload(span, meters=affected)}
            )
        for span, codes in overlaps:
            flat_overlaps.append(
                {"site": site, "kind": meter_kind, **_span_payload(span, tariffs=list(codes))}
            )

    meters.sort(key=lambda e: (str(e["site"]), str(e["kind"]), str(e["meter"])))
    demanded_seconds = sum(int(e["demanded_seconds"]) for e in meters)
    covered_seconds = sum(int(e["covered_seconds"]) for e in meters)
    uncovered = [str(e["meter"]) for e in meters if e["uncovered"]]
    demanded_sites = {site for site, _ in demanded}
    coverage_bp = ratio_bp(covered_seconds, demanded_seconds)
    worst = min(meters, key=lambda e: (int(e["coverage_bp"]), str(e["meter"])), default=None)
    longest = max(flat_gaps, key=lambda g: (int(g["seconds"]), str(g["site"])), default=None)
    rollup: Payload = {"site_count": len(site_rows)}
    rollup.update(sites_with_priced_meters=sorted(demanded_sites))
    rollup.update(
        sites_without_priced_meters=sorted(
            str(r["code"]) for r in site_rows if str(r["code"]) not in demanded_sites
        )
    )
    rollup.update(site_kind_count=len(by_site_kind), meter_count=len(meters))
    rollup.update(covered_meter_count=len(meters) - len(uncovered))
    rollup.update(uncovered_meter_count=len(uncovered), uncovered_meters=uncovered)
    rollup.update(uncovered_sites=sorted({str(e["site"]) for e in meters if e["uncovered"]}))
    rollup.update(
        excluded_retired_meter_count=excluded_retired,
        excluded_not_yet_installed_count=excluded_future,
    )
    rollup.update(demanded_meter_seconds=demanded_seconds, covered_meter_seconds=covered_seconds)
    rollup.update(uncovered_meter_seconds=demanded_seconds - covered_seconds)
    rollup.update(coverage_bp=coverage_bp, coverage_percent=format_bp(coverage_bp))
    rollup.update(
        gap_count=len(flat_gaps),
        longest_gap=longest,
        gap_seconds=sum(int(g["seconds"]) for g in flat_gaps),
    )
    rollup.update(
        overlap_count=len(flat_overlaps),
        overlap_seconds=sum(int(o["seconds"]) for o in flat_overlaps),
    )
    rollup.update(
        overlapping_tariffs=sorted({code for o in flat_overlaps for code in o["tariffs"]})
    )
    rollup.update(tariff_count=sum(int(g["tariff_count"]) for g in by_site_kind))
    rollup.update(
        open_ended_tariff_count=sum(
            1 for g in by_site_kind for t in g["tariffs"] if t["open_ended"]
        )
    )
    rollup.update(tariffs_without_priced_meters=orphans, invalid_tariffs=sorted(invalid))
    rollup.update(worst_meter=worst["meter"] if worst else None)
    attention = bool(uncovered or flat_overlaps)
    report: Payload = {"from": format_instant(start), "to": format_instant(end)}
    report.update(window_seconds=window_seconds, window_hours=round(window_seconds / 3600, 2))
    report.update(site_filter=site_code, kind_filter=kind, include_retired=include_retired)
    report.update(attention_required=attention, fully_covered=not attention, rollup=rollup)
    report.update(by_site_kind=by_site_kind, meters=meters, gaps=flat_gaps, overlaps=flat_overlaps)
    return report
