"""Crew utilisation report orchestration: validation and queries.

Rules and proxies live in ``crew_utilisation``; per-site, per-duty
and fleet aggregation lives in ``crew_utilisation_rollups``.  This
module owns the assessed-crew universe and the two batched queries.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from fractions import Fraction

from solvara import validate
from solvara.crew_utilisation import (
    DEFAULT_MAX_PCT,
    DEFAULT_MIN_PCT,
    DEFAULT_STANDARD_HOURS,
    _hours,
    member_utilisation,
)
from solvara.crew_utilisation_rollups import breakdown_rollup, fleet_rollup
from solvara.errors import NotFoundError, ValidationError
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Store
from solvara.timeutil import day_start, format_instant, parse_day, parse_instant


def _validate(
    standard_text: str, min_text: str, max_text: str
) -> tuple[Fraction, Fraction, Fraction]:
    # Exact decimal text, never float: Fraction parses "37.5"
    # exactly and refuses nan/inf spellings.
    try:
        standard, min_pct, max_pct = (
            Fraction(standard_text),
            Fraction(min_text),
            Fraction(max_text),
        )
    except (ValueError, ZeroDivisionError):
        raise ValidationError(
            "utilisation parameters must be finite numbers", code="bad_utilisation"
        ) from None
    if not 0 < standard <= 60:
        raise ValidationError(
            "standard hours per week must be in (0, 60]", code="bad_standard_hours"
        )
    if min_pct < 0 or max_pct < min_pct or max_pct > 1000:
        raise ValidationError(
            "utilisation band must satisfy 0 <= min <= max <= 1000", code="bad_utilisation_band"
        )
    return standard, min_pct, max_pct


def utilisation_report(
    store: Store,
    *,
    from_date: str,
    to_date: str,
    site_code: str | None = None,
    crew_code: str | None = None,
    include_inactive: bool = False,
    standard_hours_per_week: str = DEFAULT_STANDARD_HOURS,
    min_utilisation_pct: str = DEFAULT_MIN_PCT,
    max_utilisation_pct: str = DEFAULT_MAX_PCT,
) -> Payload:
    """Per-crew and per-site utilisation (module docstring has rules).

    Active crew only by default; a named ``crew_code`` is assessed
    regardless of status.  With ``site_code`` the assessed crew are
    those homed at the site plus anyone rostered there in the window
    (a named member is always assessed), and only that site's shifts
    count -- capacity stays the member's whole prorated week, so the
    figure reads as share of capacity spent at that site.
    """
    first, last = parse_day(from_date, "from"), parse_day(to_date, "to")
    if last < first:
        raise ValidationError("utilisation window end must not precede start", code="bad_period")
    standard, band_min, band_max = _validate(
        standard_hours_per_week, min_utilisation_pct, max_utilisation_pct
    )
    site_code = validate.optional_code(site_code, "site")
    crew_code = validate.optional_code(crew_code, "crew")
    site_id = int(get_site_row(store, site_code)["id"]) if site_code else None
    window_start = day_start(first)
    window_end = (
        day_start(last) + timedelta(days=1)
        if last < date.max
        else datetime.max.replace(tzinfo=timezone.utc)
    )
    end_stamp = "9999-12-31T24:00:00Z" if last == date.max else format_instant(window_end)
    days = (last - first).days + 1
    capacity = round(standard * 3600 * days / 7)
    threshold = float(standard * 3600 / 5)
    crew_rows = store.fetch_all(
        "SELECT crew_members.*, sites.code AS home_site_code FROM crew_members"
        " LEFT JOIN sites ON sites.id = crew_members.home_site_id"
        " WHERE (? IS NULL OR crew_members.code = ?)"
        " AND (? OR ? IS NOT NULL OR crew_members.status = 'active')"
        " ORDER BY crew_members.code",
        (crew_code, crew_code, int(include_inactive), crew_code),
    )
    if crew_code is not None and not crew_rows:
        raise NotFoundError(f"crew member not found: {crew_code}", code="crew_not_found")
    shift_rows = store.fetch_all(
        "SELECT shifts.code, shifts.duty, shifts.status, shifts.starts_at, shifts.ends_at,"
        " crew_members.code AS crew_code, sites.code AS site_code FROM shifts"
        " JOIN crew_members ON crew_members.id = shifts.crew_id"
        " JOIN sites ON sites.id = shifts.site_id"
        " WHERE shifts.starts_at < ? AND ? < shifts.ends_at"
        " AND (? IS NULL OR shifts.site_id = ?)"
        " AND (? IS NULL OR crew_members.code = ?)"
        " ORDER BY crew_members.code, shifts.starts_at, shifts.code",
        (
            end_stamp,
            format_instant(window_start),
            site_id,
            site_id,
            crew_code,
            crew_code,
        ),
    )
    eligible = {str(row["code"]): row for row in crew_rows}
    shifts_by_crew: dict[str, list[Payload]] = {code: [] for code in eligible}
    for row in shift_rows:
        code = str(row["crew_code"])
        if code not in eligible:
            continue  # inactive member outside the assessed universe
        start = max(parse_instant(str(row["starts_at"])), window_start)
        end = min(parse_instant(str(row["ends_at"])), window_end)
        if end > start:
            shifts_by_crew[code].append({**row, "clipped_start": start, "clipped_end": end})
    if site_code is not None and crew_code is None:
        keep = {
            code
            for code, row in eligible.items()
            if row["home_site_code"] == site_code or shifts_by_crew[code]
        }
        eligible = {code: row for code, row in eligible.items() if code in keep}
        shifts_by_crew = {code: shifts_by_crew[code] for code in eligible}
    members = [
        member_utilisation(
            row, shifts_by_crew[code], first, last, capacity, threshold, band_min, band_max
        )
        for code, row in eligible.items()
    ]
    sites = breakdown_rollup(members, shifts_by_crew, eligible, "site_code", threshold)
    duties = breakdown_rollup(members, shifts_by_crew, eligible, "duty", threshold)
    rollup = fleet_rollup(members, capacity, len(sites))
    return {
        "from": first.isoformat(),
        "to": last.isoformat(),
        "window_days": days,
        "site": site_code,
        "crew_filter": crew_code,
        "include_inactive": include_inactive,
        "standard_hours_per_week": float(standard),
        "standard_day_hours": round(threshold / 3600, 2),
        "capacity_seconds_per_crew": capacity,
        "capacity_hours_per_crew": _hours(capacity),
        "band": {"min_pct": float(band_min), "max_pct": float(band_max)},
        "rules": {
            "rostered": "scheduled+completed clipped, overlaps merged",
            "worked": "completed clipped, overlaps merged",
            "travel": "rostered away from home site (proxy; no travel legs recorded)",
            "overtime": "rostered beyond a standard day per UTC calendar day",
            "idle": "gap between rostered shifts beyond 11h minimum rest",
        },
        "crew": members,
        "sites": sites,
        "duties": duties,
        "rollup": rollup,
        "within_band": rollup["within_band"],
    }
