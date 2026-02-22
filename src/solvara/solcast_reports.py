"""Solar-forecasting station report: one batched network scan.

The report is one scan as of a date over every station (optionally
one sensor kind): calibration cover and days left, unverified
calibrations, published runs still unscored after their window
closed, open and critical nowcast alerts, and the mean verified
MAPE. An active station is a concern (exit 1 through the CLI) when
no verified passing calibration covers the date, cover expires
within thirty days, a calibration sits unverified, a published
run ended before the date with no verified score, a critical
alert is open, or verified MAPE averages above twenty-five
percent. Draft, suspended and retired stations report without
concerns: they are not feeding forecasts, so their stale state is
information, not an alarm. Aggregates are grouped queries keyed
by station, not a query per station, so the scan stays one pass
however large the network grows.
"""

from __future__ import annotations

from solvara import errors, validate
from solvara import solcast_stations as stations
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import date_or_today, parse_day
from solvara.units import ratio_bp

CALIBRATION_WARNING_DAYS = 30
MAPE_CONCERN_BP = 2500


def _grouped(store: Store, sql: str, params: tuple[object, ...] = ()) -> dict[int, Row]:
    rows = store.fetch_all(sql, params)
    return {int(row["station_id"]): row for row in rows}


def station_report(
    store: Store,
    *,
    sensor_kind: str | None = None,
    as_of: str | None = None,
) -> Payload:
    kind = validate.optional_choice(sensor_kind, stations.SENSOR_KINDS, "sensor_kind")
    day = date_or_today(as_of, "as_of")
    day_iso = day.isoformat()
    rows = store.fetch_all(
        "SELECT solcast_stations.*, sites.code AS site_code"
        " FROM solcast_stations"
        " JOIN sites ON sites.id = solcast_stations.site_id"
        " WHERE (? IS NULL OR solcast_stations.sensor_kind = ?)"
        " ORDER BY solcast_stations.code",
        (kind, kind),
    )
    calibrations = _grouped(
        store,
        "SELECT station_id,"
        " SUM(status = 'recorded') AS unverified,"
        " MAX(CASE WHEN status = 'verified'"
        "   AND result IN ('pass','conditional')"
        "   THEN expires_on END) AS expires_on,"
        " MAX(CASE WHEN status = 'verified'"
        "   AND result IN ('pass','conditional')"
        "   AND calibrated_on <= ? AND expires_on >= ?"
        "   THEN expires_on END) AS covering_expires_on"
        " FROM solcast_calibrations GROUP BY station_id",
        (day_iso, day_iso),
    )
    runs = _grouped(
        store,
        "SELECT r.station_id,"
        " SUM(r.status = 'published') AS published,"
        " SUM(r.status = 'published' AND date(r.valid_to) < ?"
        "   AND NOT EXISTS (SELECT 1 FROM solcast_scores s"
        "     WHERE s.run_id = r.id AND s.status = 'verified'))"
        "   AS unscored"
        " FROM solcast_runs r GROUP BY r.station_id",
        (day_iso,),
    )
    alerts = _grouped(
        store,
        "SELECT station_id,"
        " SUM(status IN ('raised','acknowledged')) AS open_alerts,"
        " SUM(severity = 'critical'"
        "   AND status IN ('raised','acknowledged'))"
        "   AS critical_open"
        " FROM solcast_alerts GROUP BY station_id",
    )
    scores = _grouped(
        store,
        "SELECT r.station_id, COUNT(*) AS verified,"
        " COALESCE(SUM(s.mape_bp), 0) AS mape_total,"
        " COALESCE(SUM(s.skill_bp), 0) AS skill_total"
        " FROM solcast_scores s"
        " JOIN solcast_runs r ON r.id = s.run_id"
        " WHERE s.status = 'verified' GROUP BY r.station_id",
    )
    presented: list[Payload] = []
    for row in rows:
        station_id = int(row["id"])
        calib = calibrations.get(station_id, {})
        run = runs.get(station_id, {})
        alert = alerts.get(station_id, {})
        score = scores.get(station_id, {})
        expires_on = calib.get("expires_on")
        covering = calib.get("covering_expires_on")
        days_left = (parse_day(str(expires_on), "expires_on") - day).days if expires_on else None
        verified_scores = int(score.get("verified") or 0)
        mean_mape = (
            int(score.get("mape_total") or 0) // verified_scores if verified_scores else None
        )
        mean_skill = (
            int(score.get("skill_total") or 0) // verified_scores if verified_scores else None
        )
        reasons: list[str] = []
        if row["status"] == "active":
            if covering is None:
                reasons.append("calibration_not_covering")
            elif days_left is not None and days_left <= CALIBRATION_WARNING_DAYS:
                reasons.append("calibration_expiring")
            if int(calib.get("unverified") or 0):
                reasons.append("unverified_calibration")
            if int(run.get("unscored") or 0):
                reasons.append("unscored_published_run")
            if int(alert.get("critical_open") or 0):
                reasons.append("critical_alert_open")
            if mean_mape is not None and mean_mape > MAPE_CONCERN_BP:
                reasons.append("mape_above_threshold")
        presented.append(
            {
                "station": row["code"],
                "site": row["site_code"],
                "sensor_kind": row["sensor_kind"],
                "status": row["status"],
                "calibration_expires_on": expires_on,
                "calibration_days_left": days_left,
                "unverified_calibrations": int(calib.get("unverified") or 0),
                "published_runs": int(run.get("published") or 0),
                "unscored_published_runs": int(run.get("unscored") or 0),
                "open_alerts": int(alert.get("open_alerts") or 0),
                "critical_open_alerts": int(alert.get("critical_open") or 0),
                "verified_scores": verified_scores,
                "mean_mape_bp": mean_mape,
                "mean_skill_bp": mean_skill,
                "concern": bool(reasons),
                "concerns": reasons,
            }
        )
    active = [row for row in presented if row["status"] == "active"]
    concerns = [row for row in presented if row["concern"]]
    return {
        "as_of": day_iso,
        "sensor_kind": kind,
        "station_count": len(presented),
        "active_count": len(active),
        "active_bp": ratio_bp(len(active), len(presented)),
        "concern_count": len(concerns),
        "has_solcast_concern": bool(concerns),
        "open_alert_count": sum(int(row["open_alerts"]) for row in presented),
        "critical_open_alert_count": sum(int(row["critical_open_alerts"]) for row in presented),
        "unscored_published_run_count": sum(
            int(row["unscored_published_runs"]) for row in presented
        ),
        "stations": presented,
    }


def require_report_kind(sensor_kind: str | None) -> str | None:
    """Validate a report sensor-kind filter outside a store scan."""
    kind = validate.optional_choice(sensor_kind, stations.SENSOR_KINDS, "sensor_kind")
    if sensor_kind is not None and kind is None:  # pragma: no cover - validator
        raise errors.ValidationError("sensor_kind is invalid", code="solcast_sensor_kind_invalid")
    return kind
