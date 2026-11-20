"""Read-only inspection compliance/aging report.

No interval/next-due date is stored on an asset or inspection, so
``--interval-days`` (default 365) is explicit caller policy: due
is last inspection on/before as-of plus interval, else
``installed_on`` plus interval, else unknown (flagged, never read
as current/overdue). Later inspections are future evidence.
In-service assets are subject; planned/decommissioned excluded; no
shorter interval is invented for conditional/fail results.
Fails only on overdue beyond ``--grace-days``; three batched
queries (sites, assets, inspections) feed the report.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

from solvara import validate
from solvara.assets import ASSET_KINDS
from solvara.errors import NotFoundError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_start, format_instant, parse_day, parse_instant
from solvara.units import median_int, ratio_bp, require_non_negative, require_positive

DEFAULT_INTERVAL_DAYS, DEFAULT_GRACE_DAYS, DEFAULT_DUE_WITHIN_DAYS = 365, 0, 30
SUBJECT_STATUSES = ("installed", "operating", "maintenance", "faulted", "curtailed")
EXCLUDED_STATUSES = ("planned", "decommissioned")
CLASSIFICATIONS = ("overdue", "due_soon", "current", "never_inspected", "excluded")
OVERDUE_BANDS = (
    ("1_30", 1, 30),
    ("31_90", 31, 90),
    ("91_180", 91, 180),
    ("181_365", 181, 365),
    ("over_365", 366, None),
)
_CLASS_ORDER = {name: index for index, name in enumerate(CLASSIFICATIONS)}


def _band(days: int) -> str | None:
    return next(
        (n for n, lo, hi in OVERDUE_BANDS if lo <= days and (hi is None or days <= hi)), None
    )


def _count(items: list[Payload], key: str, value: object) -> int:
    return sum(1 for item in items if item[key] == value)


def _flagged(items: list[Payload], flag: str) -> int:
    return sum(1 for item in items if flag in item["flags"])


def _pick(items: list[Payload], keys: str) -> list[Payload]:
    return [{key: item[key] for key in keys.split()} for item in items]


def _item(
    row: Row,
    history: list[Row],
    day: date,
    bound: datetime,
    interval: int,
    grace: int,
    due_within: int,
) -> Payload:
    status, subject = str(row["status"]), str(row["status"]) in SUBJECT_STATUSES
    past = [e for e in history if parse_instant(str(e["at"])) < bound]
    last = max(past, key=lambda e: (parse_instant(str(e["at"])), str(e["code"])), default=None)
    installed = parse_day(str(row["installed_on"])) if row["installed_on"] else None
    basis, basis_day = (
        ("last_inspection", parse_instant(str(last["at"])).date())
        if last is not None
        else ("installed_on", installed)
        if installed is not None
        else ("none", None)
    )
    due_ord = basis_day.toordinal() + interval if basis_day else None
    until = due_ord - day.toordinal() if due_ord is not None else None
    overdue = max(0, -until) if until is not None else 0
    classification = (
        "excluded"
        if not subject
        else "never_inspected"
        if until is None
        else "overdue"
        if overdue
        else "due_soon"
        if until <= due_within
        else "current"
    )
    flags = [
        name
        for name, hit in (
            ("never_inspected", subject and last is None),
            ("unknown_basis", subject and basis_day is None),
            ("future_inspection", len(history) > len(past)),
            ("last_failed", last is not None and str(last["result"]) == "fail"),
            ("last_conditional", last is not None and str(last["result"]) == "conditional"),
        )
        if hit
    ]
    return {
        "asset": row["code"],
        "site": row["site_code"],
        "kind": row["kind"],
        "status": status,
        "subject": subject,
        "classification": classification,
        "installed_on": row["installed_on"],
        "inspection_count": len(past),
        "future_inspection_count": len(history) - len(past),
        "last_inspection": last["code"] if last else None,
        "last_inspection_at": last["at"] if last else None,
        "last_result": last["result"] if last else None,
        "basis": basis,
        "basis_date": basis_day.isoformat() if basis_day else None,
        "due_date": (
            date.fromordinal(due_ord).isoformat()
            if due_ord is not None and due_ord <= date.max.toordinal()
            else None
        ),
        "days_until_due": until,
        "overdue_days": overdue if subject else 0,
        "overdue_band": _band(overdue) if subject else None,
        "beyond_grace": subject and overdue > grace,
        "flags": flags,
    }


def _summarise(items: list[Payload]) -> Payload:
    subject = [i for i in items if i["subject"]]
    days = [int(i["overdue_days"]) for i in subject if i["overdue_days"]]
    return {
        "total": len(items),
        "subject": len(subject),
        "excluded": len(items) - len(subject),
        "by_classification": {n: _count(items, "classification", n) for n in CLASSIFICATIONS},
        "overdue": _count(subject, "classification", "overdue"),
        "due_soon": _count(subject, "classification", "due_soon"),
        "current": _count(subject, "classification", "current"),
        "never_inspected": _flagged(subject, "never_inspected"),
        "unknown_basis": _flagged(subject, "unknown_basis"),
        "beyond_grace": _count(subject, "beyond_grace", True),
        "max_overdue_days": max(days, default=None),
        "compliant": not any(i["beyond_grace"] for i in subject),
    }


def aging_report(
    store: Store,
    *,
    as_of: str,
    site_code: str | None = None,
    interval_days: int = DEFAULT_INTERVAL_DAYS,
    grace_days: int = DEFAULT_GRACE_DAYS,
    due_within_days: int = DEFAULT_DUE_WITHIN_DAYS,
) -> Payload:
    """Snapshot; unknown ``--site`` errors, empty sites still roll up."""
    day = parse_day(as_of, "as_of")
    interval_days = require_positive(interval_days, "interval_days")
    grace_days = require_non_negative(grace_days, "grace_days")
    due_within_days = require_non_negative(due_within_days, "due_within_days")
    site_code = validate.optional_code(site_code, "site")
    bound = (
        day_start(day) + timedelta(days=1)
        if day < date.max
        else datetime.max.replace(tzinfo=timezone.utc)
    )
    site_rows = store.fetch_all(
        "SELECT code FROM sites WHERE (? IS NULL OR code = ?) ORDER BY code", (site_code, site_code)
    )
    if site_code is not None and not site_rows:
        raise NotFoundError(f"site not found: {site_code}", code="site_not_found")
    asset_sql = (
        "SELECT assets.*, sites.code AS site_code FROM assets JOIN sites"
        " ON sites.id = assets.site_id WHERE (? IS NULL OR sites.code = ?)"
        " ORDER BY sites.code, assets.code"
    )
    asset_rows = store.fetch_all(asset_sql, (site_code, site_code))
    history: dict[int, list[Row]] = defaultdict(list)
    insp_sql = (
        "SELECT inspections.* FROM inspections JOIN assets ON assets.id = inspections.asset_id"
        " JOIN sites ON sites.id = assets.site_id WHERE (? IS NULL OR sites.code = ?)"
        " ORDER BY inspections.at, inspections.code"
    )
    for entry in store.fetch_all(insp_sql, (site_code, site_code)):
        history[int(entry["asset_id"])].append(entry)
    items = [
        _item(
            r, history.get(int(r["id"]), []), day, bound, interval_days, grace_days, due_within_days
        )
        for r in asset_rows
    ]
    items.sort(
        key=lambda i: (
            str(i["site"]),
            _CLASS_ORDER[str(i["classification"])],
            -int(i["overdue_days"]),
            str(i["asset"]),
        )
    )
    subject = [i for i in items if i["subject"]]
    overdue = sorted(
        (i for i in subject if i["classification"] == "overdue"),
        key=lambda i: (-int(i["overdue_days"]), str(i["asset"])),
    )
    due_soon = sorted(
        (i for i in subject if i["classification"] == "due_soon"),
        key=lambda i: (int(i["days_until_due"]), str(i["asset"])),
    )
    never = [i for i in subject if "never_inspected" in i["flags"]]
    overdue_days = [int(i["overdue_days"]) for i in overdue]
    bands: dict[str, Payload] = {}
    for name, _low, _high in OVERDUE_BANDS:
        own = [i for i in overdue if i["overdue_band"] == name]
        bands[name] = {
            "count": len(own),
            "beyond_grace": _count(own, "beyond_grace", True),
            "by_kind": {k: _count(own, "kind", k) for k in ASSET_KINDS},
            "assets": [i["asset"] for i in own],
        }
    sites = [
        {"site": str(r["code"]), **_summarise([i for i in items if i["site"] == r["code"]])}
        for r in site_rows
    ]
    beyond = [i for i in subject if i["beyond_grace"]]
    rollup: Payload = {
        **_summarise(items),
        "future_inspection_assets": _flagged(items, "future_inspection"),
        "last_failed": _flagged(subject, "last_failed"),
        "last_conditional": _flagged(subject, "last_conditional"),
        "median_overdue_days": median_int(overdue_days),
        "evidenced_bp": ratio_bp(sum(1 for i in subject if i["basis"] != "none"), len(subject)),
        "sites": len(sites),
        "sites_beyond_grace": sum(1 for site in sites if site["beyond_grace"]),
    }
    return {
        "as_of": day.isoformat(),
        "as_of_end_exclusive": format_instant(bound),
        "site": site_code,
        "interval_days": interval_days,
        "grace_days": grace_days,
        "due_within_days": due_within_days,
        "rules": {
            "interval_source": "caller policy; no interval is stored on asset or inspection",
            "subject_statuses": list(SUBJECT_STATUSES),
            "excluded_statuses": list(EXCLUDED_STATUSES),
            "fails_on": "subject asset overdue by more than grace_days",
        },
        "assets": items,
        "overdue": _pick(
            overdue,
            "asset site kind status basis basis_date due_date overdue_days"
            " overdue_band beyond_grace last_inspection_at last_result",
        ),
        "due_soon": _pick(
            due_soon, "asset site kind status basis due_date days_until_due last_result"
        ),
        "never_inspected": _pick(
            never,
            "asset site kind status installed_on basis due_date" " overdue_days classification",
        ),
        "by_band": bands,
        "sites": sites,
        "rollup": rollup,
        "compliant": not beyond,
    }
