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

from __future__ import annotations  # noqa: I001

from solvara import entity, errors, validate
from solvara.render import Payload
from solvara.report_rows import share_checker
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day

from solvara.solcast_stations_records import (
    SENSOR_KINDS as SENSOR_KINDS,
    ACCURACY_CLASSES as ACCURACY_CLASSES,
    STATION_STATUSES as STATION_STATUSES,
    STATION_TRANSITIONS as STATION_TRANSITIONS,
    OPEN_STATUSES as OPEN_STATUSES,
    _SELECT as _SELECT,
    _SPEC as _SPEC,
    station_row as station_row,
    station_totals as station_totals,
    present_station as present_station,
    get_station as get_station,
    list_stations as list_stations,
    require_open_station as require_open_station,
)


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
    validate.require_range(
        "solcast", "calibration_interval_days", calibration_interval_days, 30, 730
    )
    validate.require_range("solcast", "latitude_mdeg", latitude_mdeg, -90000, 90000)
    validate.require_range("solcast", "longitude_mdeg", longitude_mdeg, -180000, 180000)
    validate.require_range("solcast", "tilt_deg", tilt_deg, 0, 90)
    validate.require_range("solcast", "azimuth_deg", azimuth_deg, 0, 359)
    validate.require_range("solcast", "sample_interval_s", sample_interval_s, 1, 3600)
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


coverage_bp = share_checker("status", "active")
