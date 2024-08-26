"""Work order, permit, inspection, fault and outage commands.

Split from ``cli_maintenance`` at the head seam: field specs and report-line declarations
live here; mutations stay in ``cli_maintenance``, which
import surface.
"""

from __future__ import annotations

import argparse

from solvara import (
    fault_aging,
    incidents,
    inspection_aging,
    maintenance,
    outage_reliability,
    permit_aging,
    safety,
    work_backlog,
)
from solvara.cli_common import (
    Columns,
    all_keys,
    entity_handler,
    lines_handler,
    list_handler,
    message_handler,
    show_handler,
    status_note_handler,
)
from solvara.render import Payload, kv, table
from solvara.store import Store
from solvara.timeutil import parse_day
from solvara.units import parse_percent_bp
from solvara.validate import require_actor

_WORK_KEYS: Columns = [
    "code",
    "asset",
    "title",
    "kind",
    "priority",
    "status",
    ("requires_permit", "permit"),
    ("assigned_to", "assigned"),
]
_PERMIT_KEYS: Columns = [
    "code",
    ("work_order", "work order"),
    "asset",
    "status",
    ("requested_by", "requested by"),
    ("issued_by", "issued by"),
    ("lock_holder", "lock holder"),
    ("expires_at", "expires"),
]


_work_add = entity_handler(
    "work_order",
    _WORK_KEYS,
    lambda a, s, actor: maintenance.add_work_order(
        s,
        actor,
        code=a.code,
        asset_code=a.asset,
        title=a.title,
        kind=a.kind,
        priority=a.priority,
        requires_permit=a.requires_permit,
        scheduled_start=a.scheduled_start,
        scheduled_end=a.scheduled_end,
        assigned_to=a.assigned_to or "",
    ),
)
_work_list = list_handler(
    "work_orders",
    [
        "code",
        "asset",
        "title",
        "priority",
        "status",
    ],
    lambda a, s: maintenance.list_work_orders(s, asset_code=a.asset, status=a.status),
)


_work_show = show_handler("work_order", _WORK_KEYS, maintenance.get_work_order)


_work_status = status_note_handler("work_order", maintenance.set_work_status, "note", "note")


def _backlog_lines(report: Payload) -> list[str]:
    """Headline, band and site tables, then the oldest chase list."""
    scope = report["site"] or "fleet"
    lines = [
        f"{scope} backlog as of {report['as_of']}: {report['open_count']} open"
        f" (open {report['status_counts']['open']},"
        f" in progress {report['status_counts']['in_progress']},"
        f" on hold {report['status_counts']['on_hold']}),"
        f" mean age {report['mean_age_days']}d median {report['median_age_days']}d"
        f" oldest {report['oldest_age_days']}d,"
        f" exposure {report['exposure_usd']} USD"
        f" (estimated {report['estimated_usd']} USD),"
        f" {report['overdue_count']} overdue, {report['unpriced_count']} unpriced,"
        f" {report['beyond_max_age_count']} beyond {report['max_age_days']}d"
    ]
    lines += table(
        list(report["bands"]),
        [
            "band",
            "count",
            ("exposure_usd", "exposure"),
            ("overdue_count", "overdue"),
            ("beyond_max_age_count", "beyond"),
            ("oldest_age_days", "oldest_d"),
        ],
    )
    lines += table(
        list(report["by_site"]),
        [
            "site",
            "count",
            ("asset_count", "assets"),
            ("exposure_usd", "exposure"),
            ("overdue_count", "overdue"),
            ("oldest_code", "oldest"),
            ("oldest_age_days", "oldest_d"),
        ],
    )
    if report["beyond_max_age"]:
        lines.append(f"beyond {report['max_age_days']}d: " + ", ".join(report["beyond_max_age"]))
    lines += [
        f"oldest {row['code']} on {row['asset']} at {row['site']}:"
        f" {row['age_days']}d ({row['band']}, {row['status']}, {row['priority']})"
        f" since {row['basis_at']} exposure {row['exposure_usd']} USD"
        + (f" overdue {row['days_overdue']}d" if row["overdue"] else "")
        for row in report["oldest_items"]
    ]
    return lines


_work_backlog = lines_handler(
    "work_backlog",
    lambda a, s: work_backlog.backlog_report(
        s,
        as_of=parse_day(a.as_of, "as_of"),
        site_code=a.site,
        max_age_days=a.max_age_days,
        oldest_limit=a.oldest,
    ),
    _backlog_lines,
    # Exit 1 when any open order is older than --max-age-days, so a
    # cron wrapper can alert on a stale backlog.
    lambda report: bool(report["attention_required"]),
)
_permit_request = entity_handler(
    "permit",
    _PERMIT_KEYS,
    lambda a, s, actor: safety.request_permit(s, actor, code=a.code, work_order_code=a.work_order),
)
_permit_issue = entity_handler(
    "permit",
    _PERMIT_KEYS,
    lambda a, s, actor: safety.issue_permit(
        s, actor, a.code, lock_holder=a.lock_holder, expires_at=a.expires_at
    ),
)
_permit_activate = message_handler(
    "permit",
    lambda a, s, actor: safety.activate_permit(s, actor, a.code),
    lambda item: f"{item['code']} active (lock applied)",
)
_permit_release = message_handler(
    "permit",
    lambda a, s, actor: safety.release_permit(s, actor, a.code),
    lambda item: f"{item['code']} released",
)
_permit_cancel = message_handler(
    "permit",
    lambda a, s, actor: safety.cancel_permit(s, actor, a.code),
    lambda item: f"{item['code']} cancelled",
)
_permit_list = list_handler(
    "permits",
    [
        "code",
        ("work_order", "work order"),
        "asset",
        "status",
        ("lock_holder", "holder"),
    ],
    lambda a, s: safety.list_permits(s, asset_code=a.asset),
)


def _inspection_add(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    item = safety.add_inspection(
        store,
        require_actor(args.actor),
        code=args.code,
        asset_code=args.asset,
        at=args.at,
        inspector=args.inspector,
        result=args.result,
        score_bp=parse_percent_bp(args.score_percent, "score_percent")
        if args.score_percent
        else None,
        findings=args.findings or "",
    )
    return {"inspection": item}, kv(item, all_keys(item)), 0


_inspection_list = list_handler(
    "inspections",
    [
        "code",
        ("asset_code", "asset"),
        "at",
        "result",
        ("score_bp", "score bp"),
    ],
    lambda a, s: safety.list_inspections(s, asset_code=a.asset),
)
_fault_add = entity_handler(
    "fault",
    [],
    lambda a, s, actor: incidents.add_fault(
        s,
        actor,
        code=a.code,
        asset_code=a.asset,
        detected_at=a.detected_at,
        severity=a.severity,
        description=a.description,
    ),
)
_fault_list = list_handler(
    "faults",
    [
        "code",
        "asset",
        "severity",
        "status",
        ("detected_at", "detected"),
    ],
    lambda a, s: incidents.list_faults(s, asset_code=a.asset, status=a.status),
)


def _fault_aging_lines(report: Payload) -> list[str]:
    """Headline, severity/site tables, then the chase lists by name.

    Critical faults past the allowance, repeat-fault assets and the
    oldest open faults are what an operator must act on, so they
    render as named lines under the tables rather than bare counts.
    """
    rollup = report["rollup"]
    scope = report["site"] or "fleet"
    def _days(value: object) -> str:
        return f"{value}d" if value is not None else "n/a"

    mean_age = _days(rollup["mean_age_days"])
    median_age = _days(rollup["median_age_days"])
    oldest_age = _days(rollup["oldest_age_days"])
    mean_close = _days(rollup["mean_close_days"])
    lines = [
        f"{scope} fault aging as of {report['as_of']}: {rollup['open']} open"
        f" (open {rollup['by_status']['open']},"
        f" acknowledged {rollup['by_status']['acknowledged']},"
        f" resolved {rollup['resolved']}),"
        f" mean age {mean_age} median {median_age} oldest {oldest_age},"
        f" {rollup['critical_old']} critical beyond {report['max_age_days']}d,"
        f" {rollup['beyond_max_age']} beyond in all,"
        f" closed in {report['window_days']}d window {rollup['closed_in_window']}"
        f" mean close {mean_close},"
        f" {rollup['repeat_assets']} repeat assets"
    ]
    lines += table(
        [
            {"severity": severity, **report["by_severity"][severity]}
            for severity in ("minor", "major", "critical")
        ],
        [
            "severity",
            "count",
            ("mean_age_days", "mean_d"),
            ("median_age_days", "median_d"),
            ("max_age_days", "oldest_d"),
            ("beyond_max_age", "beyond"),
            ("critical_old", "critical_old"),
        ],
    )
    lines += table(
        list(report["sites"]),
        [
            "site",
            "total",
            "open",
            ("oldest_open_age_days", "oldest_d"),
            ("critical_old", "critical_old"),
            ("closed_in_window", "closed"),
            ("mean_close_days", "mean_close_d"),
            ("repeat_assets", "repeat"),
            ("attention_required", "attention"),
        ],
    )
    lines += [
        f"critical old {row['code']} on {row['asset']} at {row['site']}:"
        f" {row['age_days']}d ({row['status']}) since {row['detected_at']}"
        for row in report["critical_old"]
    ]
    lines += [
        f"repeat {row['asset']} at {row['site']}: {row['faults_in_window']} faults"
        f" in {report['window_days']}d ({row['open']} open, {row['critical']} critical)"
        f" {row['first_detected_at']}..{row['last_detected_at']}:"
        f" {', '.join(row['codes'])}"
        for row in report["repeat_assets"]
    ]
    lines += [
        f"oldest {row['code']} on {row['asset']} at {row['site']}:"
        f" {row['age_days']}d ({row['band']}, {row['severity']}, {row['status']})"
        f" since {row['detected_at']}"
        for row in report["oldest_items"]
    ]
    return lines


_fault_aging = lines_handler(
    "fault_aging",
    lambda a, s: fault_aging.aging_report(
        s,
        as_of=a.as_of,
        site_code=a.site,
        max_age_days=a.max_age_days,
        window_days=a.window_days,
        repeat_min=a.repeat_min,
        oldest_limit=a.oldest,
    ),
    _fault_aging_lines,
    # Exit 1 only on a critical fault older than --max-age-days;
    # older minor/major faults and repeat assets warn at 0.
    lambda report: bool(report["attention_required"]),
)


def _reliability_lines(report: Payload) -> list[str]:
    """Fleet headline, per-site table, then the chase lists.

    Open-outage ages and repeat assets are the actionable tail, so
    they render as named lines under the table rather than counts
    an operator must re-query to act on.
    """
    scope = report["site"] or "fleet"
    lines = [
        f"{scope} {report['from']}..{report['to']}: {report['outages']} outages"
        f" ({report['unplanned_outages']} unplanned, {report['planned_outages']} planned),"
        f" downtime {report['total_duration_minutes']}m"
        f" mean {report['mean_duration_minutes']}m median {report['median_duration_minutes']}m"
        f" p90 {report['p90_duration_minutes']}m longest {report['longest_duration_minutes']}m,"
        f" availability {report['availability']}"
        f" (min {report['min_availability_bp']}bp)"
    ]
    lines += table(
        list(report["sites"]),
        [
            "site",
            ("unplanned_outages", "outages"),
            ("total_duration_minutes", "downtime_m"),
            ("median_duration_minutes", "median_m"),
            ("longest_duration_minutes", "longest_m"),
            "availability",
            ("open_outages", "open"),
            ("repeat_assets", "repeat"),
            ("below_threshold", "below"),
        ],
    )
    if report["sites_below_threshold"]:
        lines.append(
            "below threshold: " + ", ".join(str(site) for site in report["sites_below_threshold"])
        )
    lines += [
        f"open {row['code']} on {row['asset']} at {row['site']} since {row['starts_at']}:"
        f" age {row['age_minutes']}m ({row['window_minutes']}m in window)"
        + (" planned" if row["planned"] else "")
        for row in report["open_outage_ages"]
    ]
    lines += [
        f"repeat {row['asset']} at {row['site']}: {row['outages']} outages,"
        f" {row['total_duration_minutes']}m total, longest {row['longest_duration_minutes']}m"
        for row in report["repeat_assets"]
    ]
    return lines


_outage_reliability = lines_handler(
    "outage_reliability",
    lambda a, s: outage_reliability.reliability_report(
        s,
        start=outage_reliability.parse_bound(a.from_at, "from"),
        end=outage_reliability.parse_bound(a.to_at, "to"),
        site_code=a.site,
        min_availability_bp=a.min_availability_bp,
    ),
    _reliability_lines,
    # Exit 1 when the fleet or any in-scope site is under the
    # availability floor, so a cron wrapper can alert on it.
    lambda report: bool(report["below_threshold"] or report["sites_below_threshold"]),
)


def _aging_lines(report: Payload) -> list[str]:
    """Headline, per-site table, then the chase lists by name.

    Overdue locks, stale requests and expired-before-activation
    permits are what an operator must act on, so they render as
    named lines under the table rather than bare counts.
    """
    rollup = report["rollup"]
    scope = report["site"] or "fleet"
    lines = [
        f"{scope} permit aging as of {report['as_of']}: {rollup['total']} permits"
        f" ({rollup['open']} open, {rollup['terminal']} terminal),"
        f" {rollup['overdue_active']} overdue active,"
        f" {rollup['stale_requested']} stale requested"
        f" (>{report['stale_days']}d),"
        f" {rollup['issued_expired']} expired before activation"
    ]
    lines += table(
        list(report["sites"]),
        [
            "site",
            "total",
            "open",
            ("overdue_active", "overdue"),
            ("stale_requested", "stale"),
            ("issued_expired", "issued_expired"),
            ("oldest_open_age_days", "oldest_open_d"),
            "compliant",
        ],
    )
    lines += [
        f"overdue {row['code']} on {row['asset']} at {row['site']}"
        f" (holder {row['lock_holder'] or '-'}): planned end {row['expires_at']},"
        f" {row['overdue_days']}d {row['overdue_hours']}h past"
        for row in report["overdue_active"]
    ]
    lines += [
        f"stale request {row['code']} on {row['asset']} at {row['site']}"
        f" by {row['requested_by']}: {row['age_days']}d unissued"
        for row in report["requested_aging"]["permits"]
        if row["stale"]
    ]
    lines += [
        f"expired unactivated {row['code']} on {row['asset']} at {row['site']}:"
        f" issued {row['issued_at']}, planned end {row['expires_at']}"
        for row in report["issued_expired"]
    ]
    return lines


_permit_aging = lines_handler(
    "permit_aging",
    lambda a, s: permit_aging.aging_report(
        s, as_of=a.as_of, site_code=a.site, stale_days=a.stale_days
    ),
    _aging_lines,
    # Exit 1 only on an overdue active permit (lock past its planned
    # end); stale requests and expired-unactivated permits warn.
    lambda report: not report["compliant"],
)


def _inspection_aging_lines(report: Payload) -> list[str]:
    """Headline, per-site table, then the chase lists by name.

    Overdue, due-soon and never-inspected assets are what an
    operator must schedule, so they render as named lines under
    the table rather than bare counts.
    """
    rollup = report["rollup"]
    scope = report["site"] or "fleet"
    lines = [
        f"{scope} inspection aging as of {report['as_of']}: {rollup['subject']} subject"
        f" assets ({rollup['excluded']} excluded), {rollup['overdue']} overdue"
        f" ({rollup['beyond_grace']} beyond {report['grace_days']}d grace),"
        f" {rollup['due_soon']} due within {report['due_within_days']}d,"
        f" {rollup['never_inspected']} never inspected"
        f" ({rollup['unknown_basis']} unknown basis),"
        f" interval {report['interval_days']}d"
    ]
    lines += table(
        list(report["sites"]),
        [
            "site",
            "total",
            "subject",
            "overdue",
            "due_soon",
            "current",
            "never_inspected",
            "unknown_basis",
            "beyond_grace",
            ("max_overdue_days", "max_overdue_d"),
            "compliant",
        ],
    )
    lines += [
        f"overdue {row['asset']} at {row['site']} ({row['status']}): due {row['due_date']}"
        f" ({row['basis']} {row['basis_date']}), {row['overdue_days']}d past"
        f" [{row['overdue_band']}]"
        for row in report["overdue"]
    ]
    lines += [
        f"due soon {row['asset']} at {row['site']}: due {row['due_date']}"
        f" in {row['days_until_due']}d ({row['basis']})"
        for row in report["due_soon"]
    ]
    lines += [
        f"never inspected {row['asset']} at {row['site']}:"
        f" installed {row['installed_on'] or 'unknown'},"
        f" due {row['due_date'] or 'unknown'}"
        for row in report["never_inspected"]
    ]
    return lines


_inspection_aging = lines_handler(
    "inspection_aging",
    lambda a, s: inspection_aging.aging_report(
        s,
        as_of=a.as_of,
        site_code=a.site,
        interval_days=a.interval_days,
        grace_days=a.grace_days,
        due_within_days=a.due_within_days,
    ),
    _inspection_aging_lines,
    # Exit 1 only on a subject asset overdue beyond the grace
    # window; due-soon and unknown-basis assets warn at 0.
    lambda report: not report["compliant"],
)
