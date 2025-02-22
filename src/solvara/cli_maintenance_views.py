"""Maintenance report text views.

Split from ``cli_maintenance_fields`` at the rendering seam: fault
and inspection aging report lines live here; the fields module
re-exports them so handlers keep one import surface.
"""

from __future__ import annotations

from solvara.render import Payload, table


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


def _effectiveness_lines(report: Payload) -> list[str]:
    """Headline, per-kind table, then repeat/inconsistent chase lists."""
    rollup = report["rollup"]
    scope = report["site"] or "fleet"

    def _secs(value: object) -> str:
        return f"{value}s" if value is not None else "n/a"

    lines = [
        f"{scope} maintenance effectiveness {report['from']}..{report['to']}:"
        f" {rollup['assets']} assets, {rollup['faults']} faults"
        f" ({rollup['faults_resolved']} resolved, {rollup['faults_unresolved']} unresolved),"
        f" MTBF {_secs(rollup['mtbf_seconds'])} MTTR {_secs(rollup['mttr_seconds'])}"
        f" median {_secs(rollup['mttr_median_seconds'])},"
        f" {rollup['repeat_faults']} repeat faults within {report['repeat_window_days']}d"
        f" ({rollup['repeat_rate']}, max {report['max_repeat_rate_bp']}bp),"
        f" completed work {rollup['work_completed']}"
        f" planned {rollup['planned_share']} unplanned {rollup['unplanned_share']}"
    ]
    lines += table(
        list(report["by_kind"]),
        [
            "kind",
            "assets",
            "faults",
            ("mtbf_seconds", "mtbf_s"),
            ("mttr_seconds", "mttr_s"),
            ("repeat_faults", "repeats"),
            ("repeat_rate", "repeat_rate"),
            ("over_repeat_threshold", "over"),
            ("work_completed", "work"),
            ("planned_share", "planned"),
            ("unplanned_share", "unplanned"),
        ],
    )
    if report["kinds_over_threshold"]:
        lines.append("over repeat threshold: " + ", ".join(report["kinds_over_threshold"]))
    lines += [
        f"repeat {row['code']} on {row['asset']} at {row['site']}"
        f" ({row['asset_kind']}, {row['severity']}) detected {row['detected_at']}:"
        f" {row['gap_days']}d after {row['prior_repair_kind']} {row['prior_repair_code']}"
        f" repaired {row['prior_repair_at']}"
        for row in report["repeat_faults"]
    ]
    lines += [
        f"inconsistent {row['source']} {row['code']} on {row['asset']}"
        f" at {row['site']}: {row['reason']}"
        for row in report["inconsistent"]
    ]
    return lines
