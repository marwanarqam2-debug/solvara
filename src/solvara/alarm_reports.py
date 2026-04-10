"""Alarm reporting: escalations, floods, staleness and KPIs.

Escalation is severity-based: a critical alarm unacknowledged for
more than 15 minutes, major 60, warning 240; info never escalates.
Shelved and acknowledged alarms do not escalate — a human has
already taken ownership. The escalation check stamps each newly
escalated alarm once (event plus audit) and thereafter only
reports it, so running the check every minute is safe.

A flood is a burst of raises and re-raises at one site inside a
window, counted from the event ledger so re-raises of one flapping
alarm count as the noise they are.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from solvara import entity
from solvara.alarm_state import ALARM_SELECT, present_alarm, record_event
from solvara.alarms import ALARM_STATUSES, ESCALATION_MINUTES, SEVERITIES
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Store
from solvara.timeutil import (
    format_instant,
    parse_instant,
    trailing_instant_bound,
    window_stamps,
)
from solvara.units import format_bp, ratio_bp, require_non_negative, require_positive
from solvara.validate import optional_code

_SEVERITY_RANK = {"critical": 0, "major": 1, "warning": 2, "info": 3}
DEFAULT_FLOOD_THRESHOLD = 10
DEFAULT_STALE_SECONDS = 86_400


def _site_id(store: Store, site_code: str | None) -> tuple[int | None, str | None]:
    code = optional_code(site_code, "site")
    if code is None:
        return None, None
    return int(get_site_row(store, code)["id"]), code


def escalation_check(
    store: Store, actor: str, *, at: datetime, site_code: str | None = None
) -> Payload:
    """Flag and list active alarms past their acknowledgement limit."""
    with store.transaction():
        site_id, site = _site_id(store, site_code)
        rows = store.fetch_all(
            f"{ALARM_SELECT} WHERE alarms.status = 'active'"
            " AND (? IS NULL OR alarms.site_id = ?)"
            " ORDER BY alarms.raised_at, alarms.code",
            (site_id, site_id),
        )
        escalations: list[Payload] = []
        for row in rows:
            limit = ESCALATION_MINUTES[str(row["severity"])]
            raised = parse_instant(str(row["raised_at"]))
            # Elapsed compare, not raised + limit: the ready-at
            # instant is unrepresentable near the calendar maximum.
            if limit is None or at - raised <= timedelta(minutes=limit):
                continue
            newly = row["escalated_at"] is None
            age = int((at - raised).total_seconds())
            if newly:
                store.execute(
                    "UPDATE alarms SET escalated_at = ?, updated_at = ? WHERE id = ?",
                    (format_instant(at), format_instant(at), row["id"]),
                )
                detail = f"unacknowledged for {age} seconds (limit {limit} minutes)"
                record_event(store, int(row["id"]), at, actor, "escalated", detail)
                store.audit(actor, "alarm.escalate", "alarm", str(row["code"]), detail)
                row["escalated_at"] = format_instant(at)
            escalations.append(
                {
                    "code": row["code"],
                    "rule": row["rule_code"],
                    "site": row["site_code"],
                    "asset": row["asset_code"],
                    "severity": row["severity"],
                    "raised_at": row["raised_at"],
                    "age_seconds": age,
                    "limit_minutes": limit,
                    "escalated_at": row["escalated_at"],
                    "newly_escalated": newly,
                }
            )
        escalations.sort(
            key=lambda item: (_SEVERITY_RANK[str(item["severity"])], str(item["raised_at"]))
        )
        return {
            "at": format_instant(at),
            "site": site,
            "count": len(escalations),
            "newly_escalated": entity.count_flag(escalations, "newly_escalated"),
            "escalations": escalations,
        }


def flood_check(
    store: Store,
    *,
    site_code: str,
    start: datetime,
    end: datetime,
    threshold: int = DEFAULT_FLOOD_THRESHOLD,
) -> Payload:
    """Raises plus re-raises at one site in [start, end) versus a threshold."""
    start_stamp, end_stamp = window_stamps(start, end, "window")
    require_positive(threshold, "threshold")
    site = get_site_row(store, site_code)
    rows = store.fetch_all(
        "SELECT alarm_rules.code AS rule_code, COUNT(*) AS raises"
        " FROM alarm_events JOIN alarms ON alarms.id = alarm_events.alarm_id"
        " JOIN alarm_rules ON alarm_rules.id = alarms.rule_id"
        " WHERE alarms.site_id = ? AND alarm_events.kind IN ('raised', 're_raised')"
        " AND alarm_events.at >= ? AND alarm_events.at < ?"
        " GROUP BY alarm_rules.code ORDER BY raises DESC, alarm_rules.code",
        (site["id"], start_stamp, end_stamp),
    )
    raises = entity.total_of(rows, "raises")
    return {
        "site": site["code"],
        "from": start_stamp,
        "to": end_stamp,
        "threshold": threshold,
        "raises": raises,
        "flooding": raises >= threshold,
        "by_rule": [{"rule": row["rule_code"], "raises": int(row["raises"])} for row in rows],
    }


def stale_alarms(
    store: Store,
    *,
    at: datetime,
    site_code: str | None = None,
    min_age_seconds: int = DEFAULT_STALE_SECONDS,
) -> Payload:
    """Open alarms at least ``min_age_seconds`` old at ``at``."""
    require_non_negative(min_age_seconds, "min_age_seconds")
    site_id, site = _site_id(store, site_code)
    cutoff = trailing_instant_bound(at, min_age_seconds)
    rows = store.fetch_all(
        f"{ALARM_SELECT} WHERE alarms.status != 'cleared'"
        " AND alarms.raised_at <= ? AND (? IS NULL OR alarms.site_id = ?)"
        " ORDER BY alarms.raised_at, alarms.code",
        (cutoff, site_id, site_id),
    )
    alarms = [
        {
            **present_alarm(row),
            "age_seconds": int((at - parse_instant(str(row["raised_at"]))).total_seconds()),
        }
        for row in rows
    ]
    return {
        "at": format_instant(at),
        "site": site,
        "min_age_seconds": min_age_seconds,
        "count": len(alarms),
        "alarms": alarms,
    }


def _mean_seconds(total: int, count: int) -> int | None:
    """Whole-second mean, floored like the outage MTTR; None if empty."""
    return total // count if count else None


def kpis(store: Store, *, site_code: str, start: datetime, end: datetime) -> Payload:
    """Alarm KPIs for one site over [start, end).

    ``raised`` counts alarms raised in the window and drives the
    severity/status breakdowns, MTTA and MTTR; ``cleared`` counts
    clearances inside the window whenever the alarm was raised, so
    the two need not balance. Ack-within-target uses the escalation
    limit for the severity as the target; info alarms have no
    target and leave both sides of the ratio. Totals ride along
    with each mean so the arithmetic is checkable exactly.
    """
    start_stamp, end_stamp = window_stamps(start, end, "window")
    site = get_site_row(store, site_code)
    window = (site["id"], start_stamp, end_stamp)
    raised_rows = store.fetch_all(
        f"{ALARM_SELECT} WHERE alarms.site_id = ?"
        " AND alarms.raised_at >= ? AND alarms.raised_at < ?"
        " ORDER BY alarms.raised_at, alarms.code",
        window,
    )
    cleared_row = store.fetch_one(
        "SELECT COUNT(*) AS n FROM alarms WHERE site_id = ?"
        " AND cleared_at >= ? AND cleared_at < ?",
        window,
    )
    ack_total = ack_count = within = target_count = 0
    clear_total = clear_count = 0
    by_severity = dict.fromkeys(SEVERITIES, 0)
    by_status = dict.fromkeys(ALARM_STATUSES, 0)
    for row in raised_rows:
        by_severity[str(row["severity"])] += 1
        by_status[str(row["status"])] += 1
        raised = parse_instant(str(row["raised_at"]))
        if row["ack_at"]:
            ack_seconds = int((parse_instant(str(row["ack_at"])) - raised).total_seconds())
            ack_total += ack_seconds
            ack_count += 1
            limit = ESCALATION_MINUTES[str(row["severity"])]
            if limit is not None:
                target_count += 1
                within += 1 if ack_seconds <= limit * 60 else 0
        if row["cleared_at"]:
            clear_total += int((parse_instant(str(row["cleared_at"])) - raised).total_seconds())
            clear_count += 1
    top_rows = store.fetch_all(
        "SELECT alarm_rules.code AS rule_code, COUNT(*) AS raises"
        " FROM alarm_events JOIN alarms ON alarms.id = alarm_events.alarm_id"
        " JOIN alarm_rules ON alarm_rules.id = alarms.rule_id"
        " WHERE alarms.site_id = ? AND alarm_events.kind IN ('raised', 're_raised')"
        " AND alarm_events.at >= ? AND alarm_events.at < ?"
        " GROUP BY alarm_rules.code ORDER BY raises DESC, alarm_rules.code LIMIT 5",
        window,
    )
    stale_cutoff = trailing_instant_bound(end, DEFAULT_STALE_SECONDS)
    stale_rows = store.fetch_all(
        f"{ALARM_SELECT} WHERE alarms.site_id = ?"
        " AND alarms.status IN ('active', 'acknowledged')"
        " AND alarms.raised_at <= ? ORDER BY alarms.raised_at, alarms.code",
        (site["id"], stale_cutoff),
    )
    open_row = store.fetch_one(
        "SELECT COUNT(*) AS n FROM alarms WHERE site_id = ? AND status != 'cleared'",
        (site["id"],),
    )
    within_bp = ratio_bp(within, target_count)
    return {
        "site": site["code"],
        "from": start_stamp,
        "to": end_stamp,
        "raised": len(raised_rows),
        "cleared": int(cleared_row["n"]) if cleared_row else 0,
        "acked": ack_count,
        "open": int(open_row["n"]) if open_row else 0,
        "mtta_seconds": _mean_seconds(ack_total, ack_count),
        "mtta_total_seconds": ack_total,
        "mtta_count": ack_count,
        "mttr_seconds": _mean_seconds(clear_total, clear_count),
        "mttr_total_seconds": clear_total,
        "mttr_count": clear_count,
        "ack_within_target": within,
        "ack_target_count": target_count,
        "ack_within_target_bp": within_bp,
        "ack_within_target_percent": format_bp(within_bp) if within_bp is not None else None,
        "by_severity": by_severity,
        "by_status": by_status,
        "top_rules": [{"rule": row["rule_code"], "raises": int(row["raises"])} for row in top_rows],
        "stale_active": [
            {
                "code": row["code"],
                "rule": row["rule_code"],
                "severity": row["severity"],
                "status": row["status"],
                "raised_at": row["raised_at"],
                "age_seconds": int((end - parse_instant(str(row["raised_at"]))).total_seconds()),
            }
            for row in stale_rows
        ],
    }
