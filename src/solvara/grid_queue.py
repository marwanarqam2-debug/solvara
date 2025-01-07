"""Read-only grid connection queue report.

Deepens ``ixrequest report`` (per-cluster positions, overdue items)
into the fleet connection question: how old is the application
pipeline at each stage, how much export is queued against each
site's remaining grid headroom, and which live applications have
gone stale? Stage is the request status; live is draft plus the
queued stages (submitted, in study, agreement), and only queued
export counts against headroom -- a draft holds no queue position
and a terminal request no longer claims one. Age is
``as_of - submitted_on`` in whole days (no stage-entry history is
stored, so stage age is never invented). A live application
submitted after the as-of day is future-dated: counted and named,
excluded from age statistics, never stale. Stale means live and
older than ``stale_days`` (exactly that many passes) or past its
target commercial-operation date (target on the as-of day has not
passed); either reason alone exits 1. Headroom is the static
``grid_limit_w`` minus operating rated power, as ``site headroom``
defines it -- not the effective agreement ceiling at an instant.
A zero limit means none recorded: headroom and the
queued-versus-headroom judgement are ``None``, never zero, and
such a site never fails alone. Two batched queries feed it all.
"""

from __future__ import annotations

from datetime import date

from solvara import sites
from solvara.errors import ValidationError
from solvara.grid_queue_rollups import BANDS, TERMINAL, age_list, group, kw, site_entry
from solvara.interconnect_requests import (
    LIVE_STATUSES,
    QUEUED_STATUSES,
    REQUEST_STATUSES,
    TECHNOLOGIES,
)
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import mean_int, median_int, require_non_negative

DEFAULT_STALE_DAYS = 365
DEFAULT_TOP = 10


def _band(age_days: int) -> str:
    if age_days < 0:
        return "future"
    limits = ((90, "0_90"), (180, "91_180"), (365, "181_365"), (730, "366_730"))
    return next((name for limit, name in limits if age_days <= limit), "731_plus")


def _item(row: Row, day: date, stale_days: int) -> Payload:
    submitted = parse_day(str(row["submitted_on"]), "submitted_on")
    target = parse_day(str(row["target_cod_on"]), "target_cod_on")
    age = (day - submitted).days
    live = row["status"] in LIVE_STATUSES
    reasons = []
    if live and age > stale_days:
        reasons.append("age_beyond_stale_days")
    if live and target < day:
        reasons.append("target_cod_passed")
    return {
        "request": row["code"],
        "site": row["site_code"],
        "applicant": row["applicant"],
        "technology": row["technology"],
        "stage": row["status"],
        "cluster": row["cluster"],
        "poi_name": row["poi_name"],
        "capacity_w": int(row["capacity_w"]),
        "capacity_kw": kw(int(row["capacity_w"])),
        "export_w": int(row["export_w"]),
        "export_kw": kw(int(row["export_w"])),
        "submitted_on": row["submitted_on"],
        "target_cod_on": row["target_cod_on"],
        "age_days": age,
        "age_band": _band(age) if live else None,
        "days_to_target_cod": (target - day).days,
        "live": live,
        "queued": row["status"] in QUEUED_STATUSES,
        "future_dated": live and age < 0,
        "stale": bool(reasons),
        "stale_reasons": reasons,
        "days_beyond_stale": age - stale_days if "age_beyond_stale_days" in reasons else 0,
    }


def queue_report(
    store: Store,
    *,
    as_of: str,
    site_code: str | None = None,
    stale_days: int = DEFAULT_STALE_DAYS,
    top: int = DEFAULT_TOP,
) -> Payload:
    """Connection queue snapshot; unknown ``site_code`` errors."""
    day = parse_day(as_of, "as_of")
    stale_days = require_non_negative(stale_days, "stale_days")
    if top < 0:
        raise ValidationError("top must not be negative", code="negative_value")
    sites.require_site_filter(store, site_code)
    site_rows = store.fetch_all(
        "SELECT sites.*, COALESCE(SUM(CASE WHEN assets.status = 'operating'"
        " THEN assets.rated_power_w END), 0) AS operating_w FROM sites"
        " LEFT JOIN assets ON assets.site_id = sites.id"
        " WHERE (? IS NULL OR sites.code = ?) GROUP BY sites.id ORDER BY sites.code",
        (site_code, site_code),
    )
    items = [
        _item(row, day, stale_days)
        for row in store.fetch_all(
            "SELECT ix_requests.*, sites.code AS site_code FROM ix_requests"
            " JOIN sites ON sites.id = ix_requests.site_id"
            " WHERE (? IS NULL OR sites.code = ?)"
            " ORDER BY ix_requests.submitted_on, ix_requests.code",
            (site_code, site_code),
        )
    ]
    by_site: dict[str, list[Payload]] = {str(row["code"]): [] for row in site_rows}
    for item in items:
        by_site[str(item["site"])].append(item)
    entries = [site_entry(row, by_site[str(row["code"])]) for row in site_rows]
    entries.sort(
        key=lambda e: (
            -(int(e["shortfall_w"]) if e["shortfall_w"] is not None else -1),
            -int(e["queued_export_w"]),
            str(e["site"]),
        )
    )
    live = [item for item in items if item["live"]]
    queued = [item for item in items if item["queued"]]
    stale = sorted(
        (item for item in items if item["stale"]),
        key=lambda i: (-int(i["age_days"]), str(i["request"])),
    )
    ages = age_list(live)
    limited = [entry for entry in entries if entry["headroom_w"] is not None]
    oldest = sorted(
        (item for item in live if int(item["age_days"]) >= 0),
        key=lambda i: (-int(i["age_days"]), str(i["request"])),
    )[:top]
    rollup = {
        "sites": len(entries),
        "limited_sites": len(limited),
        "no_grid_limit_sites": len(entries) - len(limited),
        "applications": len(items),
        "live_applications": len(live),
        "queued_applications": len(queued),
        "draft_applications": sum(1 for item in items if item["stage"] == "draft"),
        "terminal_applications": sum(1 for item in items if item["stage"] in TERMINAL),
        "connected_applications": sum(1 for item in items if item["stage"] == "connected"),
        "capacity_w": sum(int(item["capacity_w"]) for item in items),
        "export_w": sum(int(item["export_w"]) for item in items),
        "queued_capacity_w": sum(int(item["capacity_w"]) for item in queued),
        "queued_export_w": sum(int(item["export_w"]) for item in queued),
        "queued_export_kw": kw(sum(int(item["export_w"]) for item in queued)),
        "draft_export_w": sum(int(item["export_w"]) for item in items if item["stage"] == "draft"),
        "live_export_w": sum(int(item["export_w"]) for item in live),
        "grid_limit_w": sum(int(entry["grid_limit_w"]) for entry in limited),
        "operating_rated_w": sum(int(entry["operating_rated_w"]) for entry in entries),
        "headroom_w": (sum(int(entry["headroom_w"]) for entry in limited) if limited else None),
        "queued_at_limited_sites_w": sum(int(entry["queued_export_w"]) for entry in limited),
        "queued_at_unlimited_sites_w": sum(
            int(entry["queued_export_w"]) for entry in entries if entry["headroom_w"] is None
        ),
        "shortfall_w": sum(int(entry["shortfall_w"] or 0) for entry in entries),
        "sites_over_headroom": [entry["site"] for entry in entries if entry["shortfall_w"]],
        "no_limit_sites_with_queue": [
            entry["site"]
            for entry in entries
            if entry["headroom_w"] is None and entry["queued_export_w"]
        ],
        "stale": len(stale),
        "stale_export_w": sum(int(item["export_w"]) for item in stale),
        "future_dated": sum(1 for item in items if item["future_dated"]),
        "mean_age_days": mean_int(ages),
        "median_age_days": median_int(ages),
        "max_age_days": max(ages) if ages else None,
        "oldest_application": oldest[0]["request"] if oldest else None,
    }
    return {
        "as_of": day.isoformat(),
        "site": site_code,
        "stale_days": stale_days,
        "top": top,
        "rollup": rollup,
        "by_stage": group(items, "stage", REQUEST_STATUSES),
        "by_age_band": group(live, "age_band", BANDS),
        "by_technology": group(live, "technology", TECHNOLOGIES),
        "sites": entries,
        "stale": stale,
        "oldest": oldest,
        "future_dated": [item for item in live if item["future_dated"]],
        "attention_required": bool(stale),
        "fails_on": "live application older than stale_days or past target COD",
    }
