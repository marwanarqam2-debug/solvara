"""EV charging session quality: success, interruption and dwell.

Deepens ``evcharger utilisation`` (busy time/availability) and
``charge summary`` (energy/money) with the outcome view: of the
sessions closing in the window, how many completed, interrupted or
cancelled, energy per session, and plugged-in dwell after charging.

A session belongs to the window by start date, inclusive, as in
``charge summary``. *Attempts* are closed sessions; active ones are
counted separately and never enter a rate. *Failures* are
interrupted plus cancelled; the report exits 1 (``attention``)
while the failure rate is strictly above ``--max-failure-percent``
(default 10%). Energy statistics cover counted sessions (completed
plus interrupted). No plug-out timestamp exists distinct from
``ends_at``, so idle-after-charge is an estimate: for a completed
session, plugged seconds beyond the time its net energy needed at
the weaker of charger, connector and vehicle ratings. Taper counts
towards it, so it is an upper bound on true idle dwell, for ranking
chargers/sites rather than metering. One batched query fetches the
window with charger/site/vehicle/connector ratings; rollups are
derived in memory, never per-charger queries.
"""

from __future__ import annotations

from collections import defaultdict

from solvara.errors import ValidationError
from solvara.render import Payload
from solvara.sites import require_site_filter
from solvara.store import Row, Store
from solvara.timeutil import parse_day, parse_instant
from solvara.units import format_kwh, half_up_div, mean_int, ratio_bp, require_bp

DEFAULT_MAX_FAILURE_BP = 1_000
DEFAULT_IDLE_ALLOWANCE_MINUTES = 15
# A counted session moving under a kilowatt-hour gross is a
# near-miss: plugged in, almost nothing delivered either way.
LOW_ENERGY_WH = 1_000
SHORT_SESSION_SECONDS = 900

_SELECT = (
    "SELECT s.code AS code, s.status AS status, s.starts_at AS starts_at,"
    " s.ends_at AS ends_at, s.energy_delivered_wh AS delivered_wh,"
    " s.energy_exported_wh AS exported_wh, s.soc_start_bp AS soc_start_bp,"
    " s.soc_end_bp AS soc_end_bp, c.code AS charger,"
    " c.max_power_w AS charger_w, sites.code AS site,"
    " v.code AS vehicle, v.max_charge_w AS vehicle_charge_w,"
    " v.max_discharge_w AS vehicle_discharge_w,"
    " conn.max_power_w AS connector_w"
    " FROM charging_sessions s"
    " JOIN ev_chargers c ON c.id = s.charger_id"
    " JOIN sites ON sites.id = c.site_id"
    " JOIN ev_vehicles v ON v.id = s.vehicle_id"
    " LEFT JOIN ev_connectors conn ON conn.id = s.connector_id"
    " WHERE substr(s.starts_at, 1, 10) BETWEEN ? AND ?"
)


def _derive(row: Row) -> Payload:
    """Per-session derived facts: duration, net energy, idle dwell."""
    delivered = int(row["delivered_wh"])
    exported = int(row["exported_wh"])
    net = delivered - exported
    duration: int | None = None
    if row["ends_at"]:
        start = parse_instant(str(row["starts_at"]), "starts_at")
        end = parse_instant(str(row["ends_at"]), "ends_at")
        duration = int((end - start).total_seconds())
    connector_w = int(row["connector_w"]) if row["connector_w"] is not None else None
    vehicle_w = int(row["vehicle_charge_w"] if net >= 0 else row["vehicle_discharge_w"])
    ratings = [int(row["charger_w"]), vehicle_w]
    if connector_w is not None:
        ratings.append(connector_w)
    limit_w = min(ratings)
    expected: int | None = None
    if duration is not None and net != 0 and limit_w > 0:
        expected = half_up_div(abs(net) * 3_600, limit_w)
    idle: int | None = None
    if row["status"] == "completed" and duration is not None and expected is not None:
        idle = max(0, duration - expected)
    return {
        "code": row["code"],
        "status": row["status"],
        "charger": row["charger"],
        "site": row["site"],
        "vehicle": row["vehicle"],
        "delivered_wh": delivered,
        "exported_wh": exported,
        "net_wh": net,
        "gross_wh": delivered + exported,
        "duration_seconds": duration,
        "expected_seconds": expected,
        "idle_seconds": idle,
        "soc_gain_bp": (
            int(row["soc_end_bp"]) - int(row["soc_start_bp"])
            if row["soc_end_bp"] is not None
            else None
        ),
        "soc_end_bp": row["soc_end_bp"],
    }


def _ints(rows: list[Payload], key: str) -> list[int]:
    return [int(row[key]) for row in rows if row[key] is not None]


def _median(values: list[int]) -> int | None:
    if not values:
        return None
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return half_up_div(ordered[middle - 1] + ordered[middle], 2)


def _rollup(rows: list[Payload], *, max_failure_bp: int, idle_allowance_seconds: int) -> Payload:
    """Outcome, energy and dwell metrics for one set of sessions."""
    completed = [row for row in rows if row["status"] == "completed"]
    interrupted = [row for row in rows if row["status"] == "interrupted"]
    cancelled = [row for row in rows if row["status"] == "cancelled"]
    active = [row for row in rows if row["status"] == "active"]
    counted = completed + interrupted
    attempts = len(completed) + len(interrupted) + len(cancelled)
    failures = len(interrupted) + len(cancelled)
    failure_rate = ratio_bp(failures, attempts)
    delivered = sum(int(row["delivered_wh"]) for row in counted)
    exported = sum(int(row["exported_wh"]) for row in counted)
    durations = _ints(counted, "duration_seconds")
    idles = _ints(completed, "idle_seconds")
    idle_total = sum(idles)
    idle_sessions = sum(1 for idle in idles if idle > idle_allowance_seconds)
    gains, end_socs = _ints(counted, "soc_gain_bp"), _ints(completed, "soc_end_bp")
    plugged = sum(durations)
    gross = delivered + exported
    return {
        "sessions": len(rows),
        "attempts": attempts,
        "completed_sessions": len(completed),
        "interrupted_sessions": len(interrupted),
        "cancelled_sessions": len(cancelled),
        "active_sessions": len(active),
        "failure_sessions": failures,
        "success_rate_bp": ratio_bp(len(completed), attempts),
        "interruption_rate_bp": ratio_bp(len(interrupted), attempts),
        "cancellation_rate_bp": ratio_bp(len(cancelled), attempts),
        "failure_rate_bp": failure_rate,
        "above_failure_threshold": failure_rate is not None and failure_rate > max_failure_bp,
        "energy_delivered_wh": delivered,
        "energy_delivered_kwh": format_kwh(delivered),
        "energy_exported_wh": exported,
        "net_energy_wh": delivered - exported,
        "mean_delivered_wh": mean_int([int(row["delivered_wh"]) for row in counted]),
        "median_delivered_wh": _median([int(row["delivered_wh"]) for row in counted]),
        "min_delivered_wh": min((int(row["delivered_wh"]) for row in counted), default=None),
        "max_delivered_wh": max((int(row["delivered_wh"]) for row in counted), default=None),
        "mean_net_wh": mean_int([int(row["net_wh"]) for row in counted]),
        "mean_completed_delivered_wh": mean_int([int(row["delivered_wh"]) for row in completed]),
        "mean_interrupted_delivered_wh": mean_int(
            [int(row["delivered_wh"]) for row in interrupted]
        ),
        "mean_duration_seconds": mean_int(durations),
        "median_duration_seconds": _median(durations),
        "plugged_seconds": plugged,
        "mean_power_w": half_up_div(gross * 3_600, plugged) if plugged else None,
        "zero_energy_sessions": sum(1 for row in counted if int(row["gross_wh"]) == 0),
        "low_energy_sessions": sum(1 for row in counted if int(row["gross_wh"]) < LOW_ENERGY_WH),
        "short_sessions": sum(1 for d in durations if d < SHORT_SESSION_SECONDS),
        "mean_soc_gain_bp": mean_int(gains),
        "mean_end_soc_bp": mean_int(end_socs),
        "idle_after_charge_seconds": idle_total,
        "mean_idle_after_charge_seconds": mean_int(idles),
        "max_idle_after_charge_seconds": max(idles, default=None),
        "idle_share_bp": ratio_bp(idle_total, sum(_ints(completed, "duration_seconds"))),
        "idle_sessions": idle_sessions,
        "idle_session_rate_bp": ratio_bp(idle_sessions, len(idles)),
    }


def _grouped(
    rows: list[Payload],
    key: str,
    *,
    max_failure_bp: int,
    idle_allowance_seconds: int,
) -> list[Payload]:
    """Per-charger or per-site rollups, worst failure rate first."""
    groups: dict[str, list[Payload]] = defaultdict(list)
    for row in rows:
        groups[str(row[key])].append(row)
    rolled: list[Payload] = []
    for name, members in groups.items():
        entry: Payload = {key: name}
        if key == "charger":
            entry["site"] = members[0]["site"]
        else:
            entry["charger_count"] = len({str(member["charger"]) for member in members})
        entry.update(
            _rollup(
                members,
                max_failure_bp=max_failure_bp,
                idle_allowance_seconds=idle_allowance_seconds,
            )
        )
        rolled.append(entry)
    rolled.sort(
        key=lambda entry: (
            -(int(entry["failure_rate_bp"]) if entry["failure_rate_bp"] is not None else -1),
            -int(entry["attempts"]),
            str(entry[key]),
        )
    )
    return rolled


def session_quality(
    store: Store,
    *,
    from_on: str,
    to_on: str,
    site_code: str | None = None,
    max_failure_bp: int = DEFAULT_MAX_FAILURE_BP,
    idle_allowance_minutes: int = DEFAULT_IDLE_ALLOWANCE_MINUTES,
) -> Payload:
    """Session success/interruption, energy and idle dwell; exit 1 on failures."""
    require_site_filter(store, site_code)
    require_bp(max_failure_bp, "max_failure")
    if idle_allowance_minutes < 0:
        raise ValidationError("idle_allowance_minutes must not be negative", code="negative_value")
    start_day = parse_day(from_on, "from")
    end_day = parse_day(to_on, "to")
    if end_day < start_day:
        raise ValidationError("to must not precede from", code="bad_period")
    sql = _SELECT
    params: tuple[object, ...] = (start_day.isoformat(), end_day.isoformat())
    if site_code is not None:
        sql += " AND sites.code = ?"
        params = (*params, site_code)
    sql += " ORDER BY s.starts_at, s.code"
    rows = [_derive(row) for row in store.fetch_all(sql, params)]
    allowance_seconds = idle_allowance_minutes * 60
    opts = {"max_failure_bp": max_failure_bp, "idle_allowance_seconds": allowance_seconds}
    overall = _rollup(rows, **opts)
    chargers, sites = _grouped(rows, "charger", **opts), _grouped(rows, "site", **opts)
    return {
        "site": site_code,
        "from": start_day.isoformat(),
        "to": end_day.isoformat(),
        "max_failure_bp": max_failure_bp,
        "idle_allowance_minutes": idle_allowance_minutes,
        **overall,
        "charger_count": len(chargers),
        "site_count": len(sites),
        "attention": bool(overall["above_failure_threshold"]),
        "chargers": chargers,
        "sites": sites,
    }
