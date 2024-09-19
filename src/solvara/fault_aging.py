"""Read-only fleet fault aging report.

Ages the fleet asset faults (``faults``) in their *current*
status as of a calendar day, evaluated at the end of that day
(half-open bound: next midnight UTC). This is not the EV charger
fault aging (``ev_reports.fault_aging`` over ``charger_faults``)
and not permit/work aging: no other report ages asset faults,
cross-cuts them by severity, or measures time to close. History
is not reconstructed -- no transition log exists, so
``acknowledged`` timing is unknown and a fault resolved after the
as-of day already reads resolved here.

Open means ``open`` or ``acknowledged``; age runs from
``detected_at`` in whole days, bucketed 0-7, 8-30, 31-60, 61-90
and over 90, cross-cut by severity and status. A fault detected
after the bound clamps to age zero and is flagged
``future_dated`` rather than dropped. The failing finding is a
critical fault older than ``--max-age-days`` (strictly older;
exactly at the allowance passes), so a cron wrapper can alert.

Two windowed views share the trailing ``--window-days`` window
ending at the bound: mean/median time to close for faults whose
``resolved_at`` falls in it, and repeat-fault assets (at least
``--repeat-min`` faults detected in it). Inconsistent rows --
resolved without a stamp, resolved before detection, or an open
fault carrying a resolution stamp -- are flagged and never enter
the close-time mean. Two batched queries (sites, faults joined to
asset/site) feed everything, including empty sites in the rollup.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from solvara import validate
from solvara.errors import NotFoundError, ValidationError
from solvara.incidents import FAULT_STATUSES, SEVERITIES
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_start, format_instant, parse_day, parse_instant
from solvara.units import mean_int, median_int, require_non_negative, require_positive

DEFAULT_MAX_AGE_DAYS, DEFAULT_WINDOW_DAYS = 30, 90
DEFAULT_REPEAT_MIN, DEFAULT_OLDEST_LIMIT = 2, 10
OPEN_STATUSES, BANDS = ("open", "acknowledged"), ("0_7", "8_30", "31_60", "61_90", "over_90")
_SEVERITY_RANK = {name: index for index, name in enumerate(SEVERITIES)}


def _band(age_days: int) -> str:
    limits = ((7, "0_7"), (30, "8_30"), (60, "31_60"), (90, "61_90"))
    return next((name for limit, name in limits if age_days <= limit), "over_90")


def _item(row: Row, bound: datetime, max_age_days: int) -> Payload:
    detected = parse_instant(str(row["detected_at"]))
    age_seconds = max(0, int((bound - detected).total_seconds()))
    age_days = age_seconds // 86400
    beyond = age_days > max_age_days
    critical_old = beyond and row["severity"] == "critical"
    hits = (
        ("critical_old", critical_old),
        ("beyond_max_age", beyond),
        ("future_dated", detected >= bound),
        ("open_with_resolved_at", bool(row["resolved_at"])),
    )
    flags = [name for name, hit in hits if hit]
    return {
        "code": row["code"],
        "asset": row["asset_code"],
        "asset_kind": row["asset_kind"],
        "asset_status": row["asset_status"],
        "site": row["site_code"],
        "severity": row["severity"],
        "status": row["status"],
        "detected_at": row["detected_at"],
        "description": row["description"],
        "age_seconds": age_seconds,
        "age_hours": round(age_seconds / 3600, 2),
        "age_days": age_days,
        "band": _band(age_days),
        "beyond_max_age": beyond,
        "critical_old": critical_old,
        "future_dated": detected >= bound,
        "flags": flags,
    }


def _count(items: list[Payload], key: str, value: object) -> int:
    return sum(1 for item in items if item[key] == value)


def _pick(items: list[Payload], keys: str) -> list[Payload]:
    return [{key: item[key] for key in keys.split()} for item in items]


def _summarise(items: list[Payload]) -> Payload:
    ages = [int(item["age_days"]) for item in items]
    oldest = max(items, key=lambda item: int(item["age_seconds"]), default=None)
    return {
        "count": len(items),
        "buckets": {band: _count(items, "band", band) for band in BANDS},
        "by_status": {status: _count(items, "status", status) for status in OPEN_STATUSES},
        "by_severity": {sev: _count(items, "severity", sev) for sev in SEVERITIES},
        "mean_age_days": round(sum(ages) / len(ages), 2) if ages else None,
        "median_age_days": median_int(ages),
        "max_age_days": max(ages) if ages else None,
        "oldest": {"code": oldest["code"], "age_days": oldest["age_days"]} if oldest else None,
        "beyond_max_age": _count(items, "beyond_max_age", True),
        "critical_old": _count(items, "critical_old", True),
    }


def _close_stats(durations: list[int]) -> Payload:
    """Time-to-close over exact seconds; days/hours are rounded views."""
    mean, median = mean_int(durations), median_int(durations)
    return {
        "count": len(durations),
        "mean_close_seconds": mean,
        "mean_close_hours": round(mean / 3600, 2) if mean is not None else None,
        "mean_close_days": round(mean / 86400, 2) if mean is not None else None,
        "median_close_seconds": median,
        "median_close_days": round(median / 86400, 2) if median is not None else None,
        "min_close_seconds": min(durations) if durations else None,
        "max_close_seconds": max(durations) if durations else None,
        "max_close_days": round(max(durations) / 86400, 2) if durations else None,
    }


def aging_report(
    store: Store,
    *,
    as_of: str,
    site_code: str | None = None,
    max_age_days: int = DEFAULT_MAX_AGE_DAYS,
    window_days: int = DEFAULT_WINDOW_DAYS,
    repeat_min: int = DEFAULT_REPEAT_MIN,
    oldest_limit: int = DEFAULT_OLDEST_LIMIT,
) -> Payload:
    """Fault aging snapshot; an unknown ``site_code`` errors, never
    an empty report, and unscoped every site appears in the rollup."""
    day = parse_day(as_of, "as_of")
    max_age_days = require_non_negative(max_age_days, "max_age_days")
    window_days = require_positive(window_days, "window_days")
    oldest_limit = require_non_negative(oldest_limit, "oldest")
    if repeat_min < 2:
        raise ValidationError("repeat_min must be at least 2", code="bad_threshold")
    site_code = validate.optional_code(site_code, "site")
    bound = (
        day_start(day) + timedelta(days=1)
        if day < date.max
        else datetime.max.replace(tzinfo=timezone.utc)
    )
    try:
        window_start = bound - timedelta(days=window_days)
    except OverflowError:  # as-of near year 1: window opens at the epoch floor
        window_start = datetime.min.replace(tzinfo=timezone.utc)
    site_rows = store.fetch_all(
        "SELECT code FROM sites WHERE (? IS NULL OR code = ?) ORDER BY code", (site_code, site_code)
    )
    if site_code is not None and not site_rows:
        raise NotFoundError(f"site not found: {site_code}", code="site_not_found")
    rows = store.fetch_all(
        "SELECT faults.*, assets.code AS asset_code, assets.kind AS asset_kind,"
        " assets.status AS asset_status, sites.code AS site_code FROM faults"
        " JOIN assets ON assets.id = faults.asset_id"
        " JOIN sites ON sites.id = assets.site_id"
        " WHERE (? IS NULL OR sites.code = ?)"
        " ORDER BY faults.detected_at, faults.code",
        (site_code, site_code),
    )
    open_items = sorted(
        (_item(row, bound, max_age_days) for row in rows if row["status"] in OPEN_STATUSES),
        key=lambda i: (-int(i["age_seconds"]), -_SEVERITY_RANK[str(i["severity"])], str(i["code"])),
    )
    closed: list[Payload] = []
    inconsistent: list[Payload] = []
    for row in rows:
        detected = parse_instant(str(row["detected_at"]))
        resolved = parse_instant(str(row["resolved_at"])) if row["resolved_at"] else None
        if row["status"] == "resolved" and (resolved is None or resolved < detected):
            reason = "missing_resolved_at" if resolved is None else "resolved_before_detected"
            inconsistent.append(
                {
                    "code": row["code"],
                    "site": row["site_code"],
                    "asset": row["asset_code"],
                    "reason": reason,
                }
            )
        elif row["status"] == "resolved" and resolved and window_start <= resolved < bound:
            seconds = int((resolved - detected).total_seconds())
            closed.append(
                {
                    "code": row["code"],
                    "asset": row["asset_code"],
                    "site": row["site_code"],
                    "severity": row["severity"],
                    "detected_at": row["detected_at"],
                    "resolved_at": row["resolved_at"],
                    "close_seconds": seconds,
                    "close_hours": round(seconds / 3600, 2),
                    "close_days": round(seconds / 86400, 2),
                }
            )
    closed.sort(key=lambda item: (-int(item["close_seconds"]), str(item["code"])))
    by_asset: dict[str, list[Row]] = {}
    for row in rows:
        if window_start <= parse_instant(str(row["detected_at"])) < bound:
            by_asset.setdefault(str(row["asset_code"]), []).append(row)
    repeat: list[Payload] = []
    for asset, own in by_asset.items():
        if len(own) < repeat_min:
            continue
        stamps = [str(row["detected_at"]) for row in own]
        repeat.append(
            {
                "asset": asset,
                "site": own[0]["site_code"],
                "asset_kind": own[0]["asset_kind"],
                "asset_status": own[0]["asset_status"],
                "faults_in_window": len(own),
                "open": sum(1 for row in own if row["status"] in OPEN_STATUSES),
                "critical": sum(1 for row in own if row["severity"] == "critical"),
                "by_severity": {s: sum(1 for r in own if r["severity"] == s) for s in SEVERITIES},
                "by_status": {s: sum(1 for r in own if r["status"] == s) for s in FAULT_STATUSES},
                "first_detected_at": min(stamps),
                "last_detected_at": max(stamps),
                "span_days": (parse_instant(max(stamps)) - parse_instant(min(stamps))).days,
                "codes": [str(row["code"]) for row in own],
            }
        )
    repeat.sort(key=lambda r: (-int(r["faults_in_window"]), -int(r["critical"]), str(r["asset"])))
    sites: list[Payload] = []
    for site_row in site_rows:
        code = str(site_row["code"])
        own_rows = [row for row in rows if row["site_code"] == code]
        own_open = [item for item in open_items if item["site"] == code]
        own_closed = [item for item in closed if item["site"] == code]
        mean_close = _close_stats([int(i["close_seconds"]) for i in own_closed])["mean_close_days"]
        sites.append(
            {
                "site": code,
                "total": len(own_rows),
                "open": len(own_open),
                "by_status": {
                    s: sum(1 for r in own_rows if r["status"] == s) for s in FAULT_STATUSES
                },
                "open_by_severity": {sev: _count(own_open, "severity", sev) for sev in SEVERITIES},
                "buckets": {band: _count(own_open, "band", band) for band in BANDS},
                "oldest_open_age_days": max((int(i["age_days"]) for i in own_open), default=None),
                "beyond_max_age": _count(own_open, "beyond_max_age", True),
                "critical_old": _count(own_open, "critical_old", True),
                "closed_in_window": len(own_closed),
                "mean_close_days": mean_close,
                "repeat_assets": sum(1 for item in repeat if item["site"] == code),
                "attention_required": bool(_count(own_open, "critical_old", True)),
            }
        )
    critical_old = [item for item in open_items if item["critical_old"]]
    attention = bool(critical_old)
    summary = _summarise(open_items)
    rollup: Payload = {
        "total": len(rows),
        "open": len(open_items),
        "resolved": sum(1 for row in rows if row["status"] == "resolved"),
        "by_status": {s: sum(1 for r in rows if r["status"] == s) for s in FAULT_STATUSES},
        "open_by_severity": {sev: _count(open_items, "severity", sev) for sev in SEVERITIES},
        "buckets": {band: _count(open_items, "band", band) for band in BANDS},
        "mean_age_days": summary["mean_age_days"],
        "median_age_days": summary["median_age_days"],
        "oldest_age_days": max((int(i["age_days"]) for i in open_items), default=None),
        "beyond_max_age": _count(open_items, "beyond_max_age", True),
        "critical_old": len(critical_old),
        "future_dated": _count(open_items, "future_dated", True),
        "open_with_resolved_at": sum(
            1 for r in rows if r["status"] in OPEN_STATUSES and r["resolved_at"]
        ),
        "inconsistent_resolved": len(inconsistent),
        "closed_in_window": len(closed),
        "mean_close_days": _close_stats([int(i["close_seconds"]) for i in closed])[
            "mean_close_days"
        ],
        "repeat_assets": len(repeat),
        "sites": len(sites),
        "sites_with_critical_old": sum(1 for site in sites if site["critical_old"]),
        "attention_required": attention,
    }
    return {
        "as_of": day.isoformat(),
        "as_of_end_exclusive": format_instant(bound),
        "site": site_code,
        "max_age_days": max_age_days,
        "window_days": window_days,
        "window_start": format_instant(window_start),
        "window_end_exclusive": format_instant(bound),
        "repeat_min": repeat_min,
        "rules": {
            "severities": list(SEVERITIES),
            "statuses": list(FAULT_STATUSES),
            "open_statuses": list(OPEN_STATUSES),
            "age_bands": list(BANDS),
            "age_from": "detected_at",
            "fails_on": "critical fault older than max_age_days at end of as-of day",
            "closed_window": "resolved_at in [window_start, as_of_end_exclusive)",
            "repeat_window": "detected_at in [window_start, as_of_end_exclusive)",
        },
        "faults": open_items,
        "by_severity": {
            sev: _summarise([i for i in open_items if i["severity"] == sev]) for sev in SEVERITIES
        },
        "by_status": {
            st: _summarise([i for i in open_items if i["status"] == st]) for st in OPEN_STATUSES
        },
        "bands": [
            {"band": band, **_summarise([i for i in open_items if i["band"] == band])}
            for band in BANDS
        ],
        "critical_old": _pick(critical_old, "code asset site severity status detected_at age_days"),
        "beyond_max_age": [str(i["code"]) for i in open_items if i["beyond_max_age"]],
        "oldest_items": _pick(
            open_items[:oldest_limit], "code asset site severity status detected_at age_days band"
        ),
        "closed": {
            **_close_stats([int(item["close_seconds"]) for item in closed]),
            "by_severity": {
                sev: _close_stats([int(i["close_seconds"]) for i in closed if i["severity"] == sev])
                for sev in SEVERITIES
            },
            "faults": closed,
        },
        "repeat_assets": repeat,
        "inconsistent_resolved": inconsistent,
        "sites": sites,
        "rollup": rollup,
        "attention_required": attention,
    }
