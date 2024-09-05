"""Read-only asset age / lifecycle report.

An asset stores exactly one lifecycle date of its own,
``installed_on`` (nullable); there is no commissioning date on the
asset, and the site's ``commissioned_on`` is the site's, never
attributed to its assets.  Age is therefore ``as_of - installed_on``
in whole days, banded in 365-day years.  Assets without an install
date are ``unknown`` and assets dated after the as-of day are
``future``; neither is silently aged zero, and both are excluded
from the mean/median age figures (but kept in every count and in
the rated-capacity sums, which do not depend on the date).

Stale transitions: an asset still ``planned``/``installed`` more
than ``--stale-days`` after entering that status has not completed
its move into service.  No status-history table exists, so entry
is read honestly from the row stamps: ``planned`` has no inbound
transition, so ``created_at`` is exactly when it was entered; for
every other status ``updated_at`` is the last recorded change, and
every write to the assets table is a status change, so it is when
the current status was entered.  Snapshot in current status: a
status entered after the as-of day is flagged, never stale, and
history is not reconstructed.  Exactly ``--stale-days`` passes;
one day more exits 1; unknown/future dates warn at 0.  Two batched
queries (sites, assets) feed the report.
"""

from __future__ import annotations

from datetime import date

from solvara import validate
from solvara.assets import ASSET_KINDS, ASSET_STATUSES
from solvara.errors import NotFoundError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day, parse_instant
from solvara.units import (
    format_kw,
    format_kwh,
    mean_int,
    median_int,
    ratio_bp,
    require_non_negative,
)

DEFAULT_STALE_DAYS = 180
STALE_STATUSES = ("planned", "installed")
# (band, low age days inclusive, high inclusive or None); a "year"
# here is exactly 365 days, stated in the rules so bands are stable
# across leap years instead of drifting with the calendar.
AGE_BANDS = (
    ("under_1y", 0, 364),
    ("1_to_3y", 365, 1094),
    ("3_to_5y", 1095, 1824),
    ("5_to_10y", 1825, 3649),
    ("10y_plus", 3650, None),
)
BAND_ORDER = ("future", *(name for name, _lo, _hi in AGE_BANDS), "unknown")
OLDEST_LIMIT = 10


def _band(age_days: int | None) -> str:
    if age_days is None:
        return "unknown"
    if age_days < 0:
        return "future"
    return next(n for n, lo, hi in AGE_BANDS if lo <= age_days and (hi is None or age_days <= hi))


def _count(items: list[Payload], key: str, value: object) -> int:
    return sum(1 for item in items if item[key] == value)


def _ages(items: list[Payload]) -> list[int]:
    """Ages that can honestly enter a mean/median: dated, not future."""
    return [
        int(item["age_days"])
        for item in items
        if item["age_days"] is not None and int(item["age_days"]) >= 0
    ]


def _rated(items: list[Payload]) -> int:
    return sum(int(item["rated_power_w"]) for item in items)


def _capacity(items: list[Payload]) -> int:
    return sum(int(item["capacity_wh"]) for item in items)


def _item(row: Row, day: date, stale_days: int) -> Payload:
    status = str(row["status"])
    installed = parse_day(str(row["installed_on"])) if row["installed_on"] else None
    age_days = (day - installed).days if installed is not None else None
    # planned is only ever entered at creation; any other status was
    # entered at the last recorded change (see module docstring).
    basis = "created_at" if status == "planned" else "updated_at"
    since = parse_instant(str(row[basis])).date()
    days_in_status = (day - since).days
    stale = status in STALE_STATUSES and days_in_status > stale_days
    flags = [
        name
        for name, hit in (
            ("unknown_install_date", installed is None),
            ("future_install_date", age_days is not None and age_days < 0),
            ("status_after_as_of", days_in_status < 0),
            ("stale_transition", stale),
        )
        if hit
    ]
    return {
        "asset": row["code"],
        "site": row["site_code"],
        "kind": row["kind"],
        "status": status,
        "installed_on": row["installed_on"],
        "age_days": age_days,
        "age_band": _band(age_days),
        "rated_power_w": int(row["rated_power_w"]),
        "rated_kw": format_kw(int(row["rated_power_w"])),
        "capacity_wh": int(row["capacity_wh"]),
        "capacity_kwh": format_kwh(int(row["capacity_wh"])),
        "status_since": since.isoformat(),
        "status_since_basis": basis,
        "days_in_status": days_in_status,
        "stale": stale,
        "flags": flags,
    }


def _summarise(items: list[Payload]) -> Payload:
    ages = _ages(items)
    return {
        "total": len(items),
        "dated": sum(1 for i in items if i["age_days"] is not None and i["age_days"] >= 0),
        "unknown_install_date": _count(items, "age_band", "unknown"),
        "future_install_date": _count(items, "age_band", "future"),
        "rated_power_w": _rated(items),
        "rated_kw": format_kw(_rated(items)),
        "capacity_wh": _capacity(items),
        "capacity_kwh": format_kwh(_capacity(items)),
        "mean_age_days": mean_int(ages),
        "median_age_days": median_int(ages),
        "max_age_days": max(ages, default=None),
        "stale": _count(items, "stale", True),
        "by_status": {status: _count(items, "status", status) for status in ASSET_STATUSES},
        "by_kind": {kind: _count(items, "kind", kind) for kind in ASSET_KINDS},
    }


def _group_rows(items: list[Payload], key: str, values: tuple[str, ...]) -> list[Payload]:
    rows = []
    for value in values:
        own = [item for item in items if item[key] == value]
        rows.append({key: value, **_summarise(own)})
    return rows


def _pick(rows: list[Payload], keys: str) -> list[Payload]:
    return [{key: row[key] for key in keys.split()} for row in rows]


def age_report(
    store: Store,
    *,
    as_of: str,
    site_code: str | None = None,
    stale_days: int = DEFAULT_STALE_DAYS,
) -> Payload:
    """Snapshot; unknown ``--site`` errors, empty sites still roll up."""
    day = parse_day(as_of, "as_of")
    stale_days = require_non_negative(stale_days, "stale_days")
    site_code = validate.optional_code(site_code, "site")
    site_rows = store.fetch_all(
        "SELECT code, kind, status FROM sites WHERE (? IS NULL OR code = ?) ORDER BY code",
        (site_code, site_code),
    )
    if site_code is not None and not site_rows:
        raise NotFoundError(f"site not found: {site_code}", code="site_not_found")
    asset_rows = store.fetch_all(
        "SELECT assets.*, sites.code AS site_code FROM assets JOIN sites"
        " ON sites.id = assets.site_id WHERE (? IS NULL OR sites.code = ?)"
        " ORDER BY sites.code, assets.code",
        (site_code, site_code),
    )
    items = [_item(row, day, stale_days) for row in asset_rows]
    total_rated = _rated(items)
    bands = []
    for band in BAND_ORDER:
        own = [item for item in items if item["age_band"] == band]
        bands.append(
            {
                "band": band,
                **_summarise(own),
                "rated_share_bp": ratio_bp(_rated(own), total_rated),
                "assets": [item["asset"] for item in own],
            }
        )
    stale = sorted(
        (item for item in items if item["stale"]),
        key=lambda i: (-int(i["days_in_status"]), str(i["asset"])),
    )
    dated = sorted(
        (item for item in items if item["age_days"] is not None and item["age_days"] >= 0),
        key=lambda i: (-int(i["age_days"]), str(i["asset"])),
    )
    sites = [
        {
            "site": str(row["code"]),
            "site_kind": row["kind"],
            "site_status": row["status"],
            **_summarise([i for i in items if i["site"] == row["code"]]),
            "stale_assets": [i["asset"] for i in stale if i["site"] == row["code"]],
        }
        for row in site_rows
    ]
    ages = _ages(items)
    rollup: Payload = {
        **_summarise(items),
        "dated_bp": ratio_bp(len(ages), len(items)),
        "min_age_days": min(ages, default=None),
        "oldest_asset": dated[0]["asset"] if dated else None,
        "stale_planned": sum(1 for i in stale if i["status"] == "planned"),
        "stale_installed": sum(1 for i in stale if i["status"] == "installed"),
        "sites": len(sites),
        "sites_with_stale": sum(1 for site in sites if site["stale"]),
        "attention_required": bool(stale),
    }
    return {
        "as_of": day.isoformat(),
        "site": site_code,
        "stale_days": stale_days,
        "rules": {
            "age_basis": "installed_on only; no commissioning date is stored"
            " on an asset and the site's commissioned_on is not attributed",
            "band_year_days": 365,
            "bands": list(BAND_ORDER),
            "unknown_future": "counted and capacity-summed, excluded from age means",
            "stale_statuses": list(STALE_STATUSES),
            "status_since_basis": "created_at for planned (no inbound transition),"
            " updated_at otherwise (every asset write is a status change)",
            "snapshot": "current status; status history is not reconstructed",
            "fails_on": "planned/installed asset in status more than stale_days",
        },
        "assets": items,
        "by_band": bands,
        "by_kind": _group_rows(items, "kind", ASSET_KINDS),
        "by_status": _group_rows(items, "status", ASSET_STATUSES),
        "sites": sites,
        "stale": [
            {**row, "days_beyond_stale": int(row["days_in_status"]) - stale_days}
            for row in _pick(
                stale,
                "asset site kind status installed_on age_days age_band rated_kw"
                " status_since status_since_basis days_in_status",
            )
        ],
        "oldest": _pick(
            dated[:OLDEST_LIMIT],
            "asset site kind status installed_on age_days age_band rated_kw capacity_kwh",
        ),
        "unknown_install_date": _pick(
            [i for i in items if i["age_band"] == "unknown"],
            "asset site kind status rated_kw status_since days_in_status stale",
        ),
        "future_install_date": _pick(
            [i for i in items if i["age_band"] == "future"],
            "asset site kind status installed_on age_days rated_kw",
        ),
        "rollup": rollup,
        "compliant": not stale,
        "attention_required": bool(stale),
    }
