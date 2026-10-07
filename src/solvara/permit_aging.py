"""Read-only safety-permit aging/compliance report.

Ages every lockout/tagout permit in its *current* status as of a
calendar day, evaluated at the end of that day (half-open bound:
next midnight UTC; expiring during the as-of day is past the
planned end, expiring exactly at that midnight is not). History is
not reconstructed -- no transition log exists. Age is time in
status from its lifecycle stamp: ``created_at`` requested,
``issued_at`` issued, ``updated_at`` active (the activation stamp;
no ``activated_at`` column) or cancelled, ``released_at`` released.
Planned end is ``expires_at``; an active permit past it is an
overdue release and the only failing finding. Stale unissued
requests and issued permits expired before activation warn.
Inconsistent rows (active without expiry, issued without an issue
stamp, future status stamp) are flagged. Two batched queries.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from solvara import validate
from solvara.errors import NotFoundError
from solvara.render import Payload
from solvara.safety import PERMIT_STATUSES
from solvara.store import Row, Store
from solvara.timeutil import day_start, format_instant, parse_day, parse_instant
from solvara.units import require_non_negative

DEFAULT_STALE_DAYS = 7
OPEN_STATUSES = ("requested", "issued", "active")
BUCKETS = ("0_1", "2_7", "8_30", "over_30")
_STATUS_ORDER = {status: index for index, status in enumerate(PERMIT_STATUSES)}


def _bucket(age_days: int) -> str:
    return (
        next(name for limit, name in ((1, "0_1"), (7, "2_7"), (30, "8_30")) if age_days <= limit)
        if age_days <= 30
        else "over_30"
    )


def _whole_days(seconds: int) -> int:
    """Signed whole days in ``seconds``, truncating toward zero."""
    return seconds // 86400 if seconds >= 0 else -((-seconds) // 86400)


def _status_since(row: Row) -> tuple[str, str]:
    """The stamp the current status began, and which column it is."""
    column = {"requested": "created_at", "issued": "issued_at", "released": "released_at"}.get(
        str(row["status"]), "updated_at"
    )
    return (str(row[column]), column) if row[column] else (str(row["updated_at"]), "updated_at")


def _item(row: Row, instant: datetime, stale_days: int) -> Payload:
    status = str(row["status"])
    since_text, basis = _status_since(row)
    since = parse_instant(since_text)
    age_seconds = max(0, int((instant - since).total_seconds()))
    expires = parse_instant(str(row["expires_at"])) if row["expires_at"] else None
    overdue_seconds = (
        int((instant - expires).total_seconds())
        if status == "active" and expires is not None and expires < instant
        else 0
    )
    issued_expired = status == "issued" and expires is not None and expires < instant
    stale = status == "requested" and age_seconds > stale_days * 86400
    live = status in ("issued", "active")
    flags = [
        name
        for name, hit in (
            ("overdue_release", bool(overdue_seconds)),
            ("expired_before_activation", issued_expired),
            ("stale_request", stale),
            ("missing_issued_at", live and not row["issued_at"]),
            ("missing_expiry", live and expires is None),
            ("future_dated", since > instant),
        )
        if hit
    ]
    return {
        "code": row["code"],
        "site": row["site_code"],
        "asset": row["asset_code"],
        "work_order": row["work_order_code"],
        "status": status,
        "requested_by": row["requested_by"],
        "issued_by": row["issued_by"],
        "lock_holder": row["lock_holder"],
        "requested_at": row["created_at"],
        "issued_at": row["issued_at"],
        "expires_at": row["expires_at"],
        "released_at": row["released_at"],
        "status_since": since_text,
        "age_basis": basis,
        "age_seconds": age_seconds,
        "age_hours": round(age_seconds / 3600, 2),
        "age_days": age_seconds // 86400,
        "age_bucket": _bucket(age_seconds // 86400),
        "days_to_expiry": (
            _whole_days(int((expires - instant).total_seconds()))
            if status in OPEN_STATUSES and expires is not None
            else None
        ),
        "overdue": bool(overdue_seconds),
        "overdue_seconds": overdue_seconds,
        "overdue_hours": round(overdue_seconds / 3600, 2),
        "overdue_days": overdue_seconds // 86400,
        "stale": stale,
        "flags": flags,
    }


def _count(items: list[Payload], key: str, value: object) -> int:
    return sum(1 for item in items if item[key] == value)


def _flagged(items: list[Payload], flag: str) -> int:
    return sum(1 for item in items if flag in item["flags"])


def _pick(items: list[Payload], keys: str) -> list[Payload]:
    return [{key: item[key] for key in keys.split()} for item in items]


def _summarise(items: list[Payload]) -> Payload:
    oldest = max(items, key=lambda item: int(item["age_seconds"]), default=None)
    return {
        "count": len(items),
        "buckets": {bucket: _count(items, "age_bucket", bucket) for bucket in BUCKETS},
        "mean_age_days": (
            round(sum(int(item["age_days"]) for item in items) / len(items), 2) if items else None
        ),
        "max_age_days": int(oldest["age_days"]) if oldest else None,
        "oldest": {"code": oldest["code"], "age_days": oldest["age_days"]} if oldest else None,
    }


def aging_report(
    store: Store,
    *,
    as_of: str,
    site_code: str | None = None,
    stale_days: int = DEFAULT_STALE_DAYS,
) -> Payload:
    """Permit aging snapshot; ``site_code`` scopes to one site (an
    unknown code errors, never an empty report), unscoped every site
    appears in the rollup, including sites holding no permits."""
    day = parse_day(as_of, "as_of")
    stale_days = require_non_negative(stale_days, "stale_days")
    site_code = validate.optional_code(site_code, "site")
    instant = (
        day_start(day) + timedelta(days=1)
        if day < date.max
        else datetime.max.replace(tzinfo=timezone.utc)
    )
    site_rows = store.fetch_all(
        "SELECT code FROM sites WHERE (? IS NULL OR code = ?) ORDER BY code",
        (site_code, site_code),
    )
    if site_code is not None and not site_rows:
        raise NotFoundError(f"site not found: {site_code}", code="site_not_found")
    rows = store.fetch_all(
        "SELECT permits.*, assets.code AS asset_code, sites.code AS site_code,"
        " work_orders.code AS work_order_code FROM permits"
        " JOIN assets ON assets.id = permits.asset_id"
        " JOIN sites ON sites.id = assets.site_id"
        " JOIN work_orders ON work_orders.id = permits.work_order_id"
        " WHERE (? IS NULL OR sites.code = ?)"
        " ORDER BY sites.code, permits.code",
        (site_code, site_code),
    )
    items = [_item(row, instant, stale_days) for row in rows]
    items.sort(
        key=lambda i: (
            str(i["site"]),
            _STATUS_ORDER[str(i["status"])],
            -int(i["age_seconds"]),
            str(i["code"]),
        )
    )
    by_status = {
        status: _summarise([item for item in items if item["status"] == status])
        for status in PERMIT_STATUSES
    }
    overdue = sorted(
        (item for item in items if item["overdue"]),
        key=lambda item: (-int(item["overdue_seconds"]), str(item["code"])),
    )
    requested = sorted(
        (item for item in items if item["status"] == "requested"),
        key=lambda item: (-int(item["age_seconds"]), str(item["code"])),
    )
    issued_expired = [i for i in items if "expired_before_activation" in i["flags"]]
    sites: list[Payload] = []
    for site_row in site_rows:
        code = str(site_row["code"])
        own = [item for item in items if item["site"] == code]
        open_own = [item for item in own if item["status"] in OPEN_STATUSES]
        sites.append(
            {
                "site": code,
                "total": len(own),
                "open": len(open_own),
                "by_status": {st: _count(own, "status", st) for st in PERMIT_STATUSES},
                "overdue_active": _count(own, "overdue", True),
                "stale_requested": _count(own, "stale", True),
                "issued_expired": _flagged(own, "expired_before_activation"),
                "oldest_open_age_days": (
                    max(int(item["age_days"]) for item in open_own) if open_own else None
                ),
                "compliant": not any(item["overdue"] for item in own),
            }
        )
    compliant = not overdue
    rollup: Payload = {
        "total": len(items),
        "open": sum(1 for item in items if item["status"] in OPEN_STATUSES),
        "terminal": sum(1 for item in items if item["status"] not in OPEN_STATUSES),
        "by_status": {status: by_status[status]["count"] for status in PERMIT_STATUSES},
        "buckets": {bucket: _count(items, "age_bucket", bucket) for bucket in BUCKETS},
        "overdue_active": len(overdue),
        "stale_requested": sum(1 for item in requested if item["stale"]),
        "issued_expired": len(issued_expired),
        "active_missing_expiry": sum(
            1 for item in items if item["status"] == "active" and item["expires_at"] is None
        ),
        "future_dated": _flagged(items, "future_dated"),
        "sites": len(sites),
        "sites_with_overdue": sum(1 for site in sites if site["overdue_active"]),
        "compliant": compliant,
    }
    return {
        "as_of": day.isoformat(),
        "as_of_end_exclusive": format_instant(instant),
        "site": site_code,
        "stale_days": stale_days,
        "rules": {
            "statuses": list(PERMIT_STATUSES),
            "open_statuses": list(OPEN_STATUSES),
            "age_buckets": list(BUCKETS),
            "planned_end": "expires_at",
            "fails_on": "active permit past expires_at at end of as-of day",
        },
        "permits": items,
        "by_status": by_status,
        "overdue_active": _pick(
            overdue,
            "code site asset work_order lock_holder expires_at overdue_days overdue_hours",
        ),
        "requested_aging": {
            **_summarise(requested),
            "stale_days": stale_days,
            "stale_count": rollup["stale_requested"],
            "permits": _pick(
                requested,
                "code site asset requested_by requested_at age_days age_bucket stale",
            ),
        },
        "issued_expired": _pick(
            issued_expired,
            "code site asset issued_at expires_at days_to_expiry",
        ),
        "sites": sites,
        "rollup": rollup,
        "compliant": compliant,
    }
