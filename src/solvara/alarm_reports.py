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

from solvara.alarm_state import ALARM_SELECT, present_alarm, record_event
from solvara.alarms import ESCALATION_MINUTES
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Store
from solvara.timeutil import format_instant, parse_instant, require_period
from solvara.units import require_non_negative, require_positive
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
            if limit is None or raised + timedelta(minutes=limit) >= at:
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
            "newly_escalated": sum(1 for item in escalations if item["newly_escalated"]),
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
    require_period(start, end, "window")
    require_positive(threshold, "threshold")
    site = get_site_row(store, site_code)
    rows = store.fetch_all(
        "SELECT alarm_rules.code AS rule_code, COUNT(*) AS raises"
        " FROM alarm_events JOIN alarms ON alarms.id = alarm_events.alarm_id"
        " JOIN alarm_rules ON alarm_rules.id = alarms.rule_id"
        " WHERE alarms.site_id = ? AND alarm_events.kind IN ('raised', 're_raised')"
        " AND alarm_events.at >= ? AND alarm_events.at < ?"
        " GROUP BY alarm_rules.code ORDER BY raises DESC, alarm_rules.code",
        (site["id"], format_instant(start), format_instant(end)),
    )
    raises = sum(int(row["raises"]) for row in rows)
    return {
        "site": site["code"],
        "from": format_instant(start),
        "to": format_instant(end),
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
    cutoff = format_instant(at - timedelta(seconds=min_age_seconds))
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
