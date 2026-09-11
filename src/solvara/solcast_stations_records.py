"""Solar-forecasting irradiance stations: the sensor envelope.

Split from ``solcast_stations`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``solcast_stations``, which
import surface.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store

SENSOR_KINDS = ("pyranometer", "pyrheliometer", "reference_cell", "sky_imager")
ACCURACY_CLASSES = ("secondary", "first_class", "reference")
STATION_STATUSES = ("draft", "active", "suspended", "retired")
STATION_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
OPEN_STATUSES = ("draft", "active", "suspended")

_SELECT = (
    "SELECT solcast_stations.*, sites.code AS site_code"
    " FROM solcast_stations"
    " JOIN sites ON sites.id = solcast_stations.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "sensor_kind",
    "status",
    "installed_on",
    "calibration_interval_days",
    "accuracy_class",
    "latitude_mdeg",
    "longitude_mdeg",
    "tilt_deg",
    "azimuth_deg",
    "sample_interval_s",
    "created_by",
    "approved_by",
    "approved_on",
    "retired_by",
    "retired_on",
    *entity.SPEC_TAIL,
)
station_row = entity.row_lookup(
    _SELECT, "solcast_stations", "solar-forecasting station", "solcast_station_not_found"
)


def station_totals(store: Store, station_id: object) -> Row:
    """Child-record figures derived from calibration/run/alert rows."""
    return entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM solcast_calibrations"
            "   WHERE station_id = ? AND status <> 'void')"
            "   AS calibrations,"
            " (SELECT COUNT(*) FROM solcast_calibrations"
            "   WHERE station_id = ? AND status = 'verified')"
            "   AS verified_calibrations,"
            " (SELECT COUNT(*) FROM solcast_calibrations"
            "   WHERE station_id = ? AND status = 'recorded')"
            "   AS unverified_calibrations,"
            " (SELECT MAX(expires_on) FROM solcast_calibrations"
            "   WHERE station_id = ? AND status = 'verified'"
            "   AND result IN ('pass','conditional'))"
            "   AS calibration_expires_on,"
            " (SELECT COUNT(*) FROM solcast_runs"
            "   WHERE station_id = ? AND status <> 'void') AS runs,"
            " (SELECT COUNT(*) FROM solcast_runs"
            "   WHERE station_id = ? AND status = 'published')"
            "   AS published_runs,"
            " (SELECT COUNT(*) FROM solcast_alerts"
            "   WHERE station_id = ?"
            "   AND status IN ('raised','acknowledged'))"
            "   AS open_alerts,"
            " (SELECT COUNT(*) FROM solcast_alerts"
            "   WHERE station_id = ? AND severity = 'critical'"
            "   AND status IN ('raised','acknowledged'))"
            "   AS critical_open_alerts,"
            " (SELECT COUNT(*) FROM solcast_scores s"
            "   JOIN solcast_runs r ON r.id = s.run_id"
            "   WHERE r.station_id = ? AND s.status = 'verified')"
            "   AS verified_scores,"
            " (SELECT COALESCE(SUM(s.mape_bp), 0)"
            "   FROM solcast_scores s"
            "   JOIN solcast_runs r ON r.id = s.run_id"
            "   WHERE r.station_id = ? AND s.status = 'verified')"
            "   AS mape_bp_total",
            (station_id,) * 10,
        )
    )


def present_station(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    totals = station_totals(store, row["id"])
    presented.update(
        entity.int_totals(
            totals,
            "calibrations",
            "verified_calibrations",
            "unverified_calibrations",
            "runs",
            "published_runs",
            "open_alerts",
            "critical_open_alerts",
            "verified_scores",
        )
    )
    presented["calibration_expires_on"] = totals["calibration_expires_on"]
    verified = int(totals["verified_scores"])
    presented["mean_mape_bp"] = int(totals["mape_bp_total"]) // verified if verified else None
    presented["samples_per_day"] = 86400 // int(row["sample_interval_s"])
    return presented


get_station = entity.derived_presenter(station_row, present_station)
list_stations = entity.presenting_lister(
    "list_stations",
    _SELECT,
    _SPEC,
    "solcast_stations.installed_on, solcast_stations.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        (
            "sensor_kind",
            "solcast_stations.sensor_kind",
            validate.choice_filter(SENSOR_KINDS, "sensor_kind"),
        ),
        (
            "status",
            "solcast_stations.status",
            validate.choice_filter(STATION_STATUSES, "status"),
        ),
        (
            "accuracy_class",
            "solcast_stations.accuracy_class",
            validate.choice_filter(ACCURACY_CLASSES, "accuracy_class"),
        ),
    ),
    get_station,
)


def require_open_station(store: Store, code: str) -> Row:
    """Station row for a calibration; retired stations take none."""
    row = station_row(store, code)
    if row["status"] not in OPEN_STATUSES:
        raise errors.ConflictError(
            f"solar-forecasting station {code} is {row['status']}",
            code="solcast_station_retired",
        )
    return row
