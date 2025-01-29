"""Transmission capacity report: headroom against the live rating.

One batched scan over lines with their latest verified dynamic
rating, sensor health and confirmed bookings as of a date. The
report is a concern (exit 1 through the CLI) when an active line
has no verified assessment in the last thirty days, no active
in-calibration sensor, a verified rating below the static nameplate
(the corridor is derated), or confirmed bookings covering the
as-of date that exceed the current ceiling — capacity sold against
weather that no longer holds.
"""

from __future__ import annotations

from datetime import timedelta

from solvara import entity, sites
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import date_or_today
from solvara.units import ratio_bp


def capacity_report(
    store: Store, site_code: str | None = None, as_of: str | None = None
) -> Payload:
    sites.require_site_filter(store, site_code)
    day = date_or_today(as_of, "as_of")
    fresh_after = (day - timedelta(days=30)).isoformat()
    rows = store.fetch_all(
        "SELECT dlr_lines.code, dlr_lines.status,"
        " dlr_lines.static_rating_w, dlr_lines.emergency_rating_w,"
        " sites.code AS site_code,"
        " (SELECT dynamic_rating_w FROM dlr_assessments"
        "   WHERE line_id = dlr_lines.id AND status = 'verified'"
        "   ORDER BY assessed_on DESC, id DESC LIMIT 1)"
        "   AS dynamic_rating_w,"
        " (SELECT assessed_on FROM dlr_assessments"
        "   WHERE line_id = dlr_lines.id AND status = 'verified'"
        "   ORDER BY assessed_on DESC, id DESC LIMIT 1)"
        "   AS assessed_on,"
        " (SELECT COUNT(*) FROM dlr_sensors"
        "   WHERE line_id = dlr_lines.id AND status = 'active'"
        "   AND calibration_due_on >= ?) AS live_sensors,"
        " (SELECT COALESCE(SUM(capacity_w), 0) FROM dlr_bookings"
        "   WHERE line_id = dlr_lines.id AND status = 'confirmed'"
        "   AND starts_on <= ? AND ends_on > ?) AS booked_w,"
        " (SELECT COALESCE(SUM(capacity_w * price_cents_per_kw), 0)"
        "   FROM dlr_bookings WHERE line_id = dlr_lines.id"
        "   AND status IN ('confirmed','completed')) AS booked_value"
        " FROM dlr_lines"
        " JOIN sites ON sites.id = dlr_lines.site_id"
        " WHERE (? IS NULL OR sites.code = ?)"
        " ORDER BY dlr_lines.code",
        (day.isoformat(), day.isoformat(), day.isoformat(), site_code, site_code),
    )
    line_rows: list[Payload] = []
    for row in rows:
        static_w = int(row["static_rating_w"])
        dynamic_w = row["dynamic_rating_w"]
        ceiling_w = int(dynamic_w) if dynamic_w is not None else static_w
        booked_w = int(row["booked_w"])
        active = str(row["status"]) == "active"
        stale = row["assessed_on"] is None or str(row["assessed_on"]) < fresh_after
        derated = dynamic_w is not None and int(dynamic_w) < static_w
        over_booked = booked_w > ceiling_w
        concern = bool(
            active
            and (stale or derated or over_booked or int(row["live_sensors"]) == 0)
        )
        line_rows.append(
            {
                "line": row["code"],
                "site": row["site_code"],
                "status": row["status"],
                "static_rating_w": static_w,
                "emergency_rating_w": int(row["emergency_rating_w"]),
                "dynamic_rating_w": int(dynamic_w) if dynamic_w is not None else None,
                "ceiling_w": ceiling_w,
                "uplift_bp": ratio_bp(ceiling_w - static_w, static_w),
                "assessed_on": row["assessed_on"],
                "live_sensors": int(row["live_sensors"]),
                "booked_w": booked_w,
                "headroom_w": ceiling_w - booked_w,
                "utilization_bp": ratio_bp(booked_w, ceiling_w),
                "booked_value_cents": int(row["booked_value"]) // 1000,
                "stale_assessment": stale,
                "derated": derated,
                "over_booked": over_booked,
                "concern": concern,
            }
        )
    return {
        "as_of": day.isoformat(),
        "site": site_code,
        "line_count": len(line_rows),
        "active_count": entity.count_where(line_rows, "status", "active"),
        "concern_count": entity.count_flag(line_rows, "concern"),
        "derated_count": entity.count_flag(line_rows, "derated"),
        "static_rating_w": entity.total_of(line_rows, "static_rating_w"),
        "ceiling_w": entity.total_of(line_rows, "ceiling_w"),
        "booked_w": entity.total_of(line_rows, "booked_w"),
        "headroom_w": entity.total_of(line_rows, "headroom_w"),
        "booked_value_cents": entity.total_of(line_rows, "booked_value_cents"),
        "has_dlr_concern": any(bool(r["concern"]) for r in line_rows),
        "lines": line_rows,
    }
