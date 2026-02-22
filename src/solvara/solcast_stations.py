"""Solar-forecasting irradiance stations: the sensor envelope.

A station fixes what every calibration, forecast run, accuracy
score and nowcast alert under it is judged against: one
forecasting-grade sensor (pyranometer, pyrheliometer, reference
cell or sky imager) at one site, its geometry (latitude,
longitude, tilt, azimuth in integer milli-degrees/degrees so no
float error enters), its sampling interval, its accuracy class
and how often it must be recalibrated. One live station per site,
sensor kind and orientation, so the same instrument cannot be
registered twice under two codes and double-counted in network
coverage. Approval is second-person and needs a verified passing
(or conditional) calibration covering the approval date: a station
never operates on an uncalibrated sensor, and returning from
suspension re-checks that cover. Retiring is second-person and
needs no open nowcast alert. Calibration, run, alert and verified
score figures are derived from child rows, never typed.

Distinct from weather stations (the measured resource record,
whose pyranometer samples feed performance ratios) and from asset
telemetry (inverter/array sensor streams): this register is the
forecasting network's own fleet and calibration state.
"""

from __future__ import annotations

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import ratio_bp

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


def require_active_station(store: Store, code: str) -> Row:
    """Station row for a run or alert; only active stations forecast."""
    row = require_open_station(store, code)
    if row["status"] != "active":
        raise errors.ConflictError(
            f"solar-forecasting station {code} is {row['status']};"
            " forecast runs and nowcast alerts need an active station",
            code="solcast_station_not_active",
        )
    return row


def _require_range(label: str, value: int, low: int, high: int) -> None:
    if not low <= value <= high:
        raise errors.ValidationError(
            f"{label} must be between {low} and {high}",
            code=f"solcast_{label}_out_of_range",
        )


def add_station(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    sensor_kind: str,
    installed_on: str,
    calibration_interval_days: int,
    accuracy_class: str,
    latitude_mdeg: int,
    longitude_mdeg: int,
    tilt_deg: int = 0,
    azimuth_deg: int = 180,
    sample_interval_s: int = 60,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    sensor_kind = validate.require_choice(sensor_kind, SENSOR_KINDS, "sensor_kind")
    accuracy_class = validate.require_choice(accuracy_class, ACCURACY_CLASSES, "accuracy_class")
    installed = parse_day(installed_on, "installed_on").isoformat()
    _require_range("calibration_interval_days", calibration_interval_days, 30, 730)
    _require_range("latitude_mdeg", latitude_mdeg, -90000, 90000)
    _require_range("longitude_mdeg", longitude_mdeg, -180000, 180000)
    _require_range("tilt_deg", tilt_deg, 0, 90)
    _require_range("azimuth_deg", azimuth_deg, 0, 359)
    _require_range("sample_interval_s", sample_interval_s, 1, 3600)
    if sensor_kind == "pyrheliometer" and tilt_deg == 0:
        raise errors.ValidationError(
            "a pyrheliometer tracks the sun; tilt_deg 0 is a fixed"
            " horizontal mount it cannot be read from",
            code="solcast_pyrheliometer_tilt",
        )
    if sensor_kind == "sky_imager" and sample_interval_s > 300:
        raise errors.ValidationError(
            "a sky imager sampling slower than 300s cannot feed"
            " nowcasts; sample_interval_s must be at most 300",
            code="solcast_sky_imager_interval",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = get_site_row(store, site_code)
        clash = store.fetch_one(
            "SELECT code FROM solcast_stations WHERE site_id = ?"
            " AND sensor_kind = ? AND tilt_deg = ? AND azimuth_deg = ?"
            " AND status <> 'retired'",
            (site["id"], sensor_kind, tilt_deg, azimuth_deg),
        )
        if clash is not None:
            raise errors.ConflictError(
                f"site {site_code} already has live {sensor_kind}"
                f" station {clash['code']} at tilt {tilt_deg}"
                f" azimuth {azimuth_deg}",
                code="solcast_station_duplicate_orientation",
            )
        return entity.create_row(
            store,
            actor,
            table="solcast_stations",
            label="solar-forecasting station",
            values={
                "code": code,
                "site_id": site["id"],
                "sensor_kind": sensor_kind,
                "status": "draft",
                "installed_on": installed,
                "calibration_interval_days": calibration_interval_days,
                "accuracy_class": accuracy_class,
                "latitude_mdeg": latitude_mdeg,
                "longitude_mdeg": longitude_mdeg,
                "tilt_deg": tilt_deg,
                "azimuth_deg": azimuth_deg,
                "sample_interval_s": sample_interval_s,
                "created_by": actor,
                "approved_by": None,
                "approved_on": None,
                "retired_by": None,
                "retired_on": None,
                "note": note,
            },
            audit_action="solstation.add",
            entity="solcast_station",
            detail=f"{site_code} {sensor_kind} {accuracy_class}",
            present_row=lambda s, c: get_station(s, c),
        )


def calibration_covering(store: Store, station_id: object, day: str) -> Row | None:
    """Verified pass/conditional calibration covering ``day``, if any."""
    return store.fetch_one(
        "SELECT code, expires_on FROM solcast_calibrations"
        " WHERE station_id = ? AND status = 'verified'"
        " AND result IN ('pass','conditional')"
        " AND calibrated_on <= ? AND expires_on >= ?"
        " ORDER BY expires_on DESC LIMIT 1",
        (station_id, day, day),
    )


def set_station_status(
    store: Store, actor: str, code: str, status: str, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, STATION_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = station_row(store, code)
        entity.check_transition(
            "solar-forecasting station",
            code,
            str(row["status"]),
            target,
            STATION_TRANSITIONS,
        )
        extra: dict[str, object] = {}
        if target == "active":
            if day < str(row["installed_on"]):
                raise errors.ValidationError(
                    f"activation on {day} precedes installed_on" f" {row['installed_on']}",
                    code="solcast_activated_before_installed",
                )
            if row["status"] == "draft":
                entity.second_person(
                    row,
                    "created_by",
                    actor,
                    "solar-forecasting station",
                    code,
                    "registered",
                    "approve it",
                )
                extra = {"approved_by": actor, "approved_on": day}
            if calibration_covering(store, row["id"], day) is None:
                raise errors.ConflictError(
                    f"solar-forecasting station {code} has no verified"
                    f" passing calibration covering {day}; calibrate"
                    " and verify before operating",
                    code="solcast_calibration_not_covering",
                )
        if target == "retired":
            entity.second_person(
                row,
                "created_by",
                actor,
                "solar-forecasting station",
                code,
                "registered",
                "retire it",
            )
            if day < str(row["installed_on"]):
                raise errors.ValidationError(
                    f"retired_on {day} precedes installed_on" f" {row['installed_on']}",
                    code="solcast_retired_before_installed",
                )
            entity.require_no_blockers(
                store,
                row,
                "solar-forecasting station",
                (
                    (
                        "SELECT code FROM solcast_alerts"
                        " WHERE station_id = ?"
                        " AND status IN ('raised','acknowledged')"
                        " ORDER BY code LIMIT 1",
                        "open nowcast alert",
                        "solcast_alerts_open",
                    ),
                    (
                        "SELECT code FROM solcast_calibrations"
                        " WHERE station_id = ? AND status = 'recorded'"
                        " ORDER BY code LIMIT 1",
                        "unverified calibration",
                        "solcast_calibrations_unverified",
                    ),
                ),
            )
            extra = {"retired_by": actor, "retired_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="solcast_stations",
            label="solar-forecasting station",
            row=row,
            target=target,
            transitions=STATION_TRANSITIONS,
            audit_action="solstation.status",
            entity="solcast_station",
            extra=extra,
        )
        return get_station(store, code)


def coverage_bp(stations: list[Payload]) -> int | None:
    """Share of listed stations currently active, in basis points."""
    active = sum(1 for row in stations if row["status"] == "active")
    return ratio_bp(active, len(stations))
