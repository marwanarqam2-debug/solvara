"""CLI for solar forecasting and the irradiance sensor network."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import (
    solcast_alerts,
    solcast_calibrations,
    solcast_reports,
    solcast_runs,
    solcast_scores,
    solcast_stations,
)
from solvara.cli_common import SubParsers

_F = _cf.field
REQ = _cf.REQ
_NOTE = _cf.NOTE_FIELD
_ON = _cf.ON_FIELD
_STATION_REQ, _STATION_FILTER = _cf.ref_fields("station")
_RUN_REQ, _RUN_FILTER = _cf.ref_fields("run")

_report_lines = _cf.report_lines(
    "{station_count} solar-forecasting stations ({active_count} active) "
    "as of {as_of}: {concern_count} with concerns, "
    "{open_alert_count} open nowcast alerts "
    "({critical_open_alert_count} critical), "
    "{unscored_published_run_count} unscored published runs",
    (
        "stations",
        [
            "station",
            "site",
            "sensor_kind",
            "status",
            "calibration_expires_on",
            "calibration_days_left",
            "open_alerts",
            "mean_mape_bp",
            "concern",
        ],
    ),
)


def register(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "solstation",
        "solar-forecasting station",
        "solcast_station",
        ["code", "site", "sensor_kind", "status", "calibration_expires_on"],
        add=(
            solcast_stations.add_station,
            (
                _F("code"),
                _cf.SITE_FIELD,
                _F(
                    "--sensor-kind",
                    choices=solcast_stations.SENSOR_KINDS,
                    **REQ,
                ),
                _F("--installed-on", **REQ),
                _F("--calibration-interval-days", conv=int, **REQ),
                _F(
                    "--accuracy-class",
                    choices=solcast_stations.ACCURACY_CLASSES,
                    **REQ,
                ),
                _F("--latitude-mdeg", conv=int, **REQ),
                _F("--longitude-mdeg", conv=int, **REQ),
                _F("--tilt-deg", conv=_cf.opt(int, 0)),
                _F("--azimuth-deg", conv=_cf.opt(int, 180)),
                _F("--sample-interval-s", conv=_cf.opt(int, 60)),
                _NOTE,
            ),
        ),
        list_filters=(
            _cf.SITE_FILTER_FIELD,
            _F("--sensor-kind", choices=solcast_stations.SENSOR_KINDS),
            _F("--status", choices=solcast_stations.STATION_STATUSES),
            _F("--accuracy-class", choices=solcast_stations.ACCURACY_CLASSES),
        ),
        get_one=solcast_stations.get_station,
        list_fn=solcast_stations.list_stations,
        status=(
            solcast_stations.set_station_status,
            solcast_stations.STATION_STATUSES,
            (_ON,),
        ),
        extra=(
            _cf.lines_report_command(
                "report",
                "calibration, scoring and nowcast concerns",
                "solcast_station_report",
                solcast_reports.station_report,
                (
                    _F("--sensor-kind", choices=solcast_stations.SENSOR_KINDS),
                    _F("--as-of"),
                ),
                _report_lines,
                negative="has_solcast_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "solcalib",
        "irradiance calibration",
        "solcast_calibration",
        ["code", "station", "method", "result", "status", "expires_on"],
        add=(
            solcast_calibrations.add_calibration,
            (
                _F("code"),
                _STATION_REQ,
                _F("--method", choices=solcast_calibrations.METHODS, **REQ),
                _F("--calibrated-on", **REQ),
                _F("--reference-ref", **REQ),
                _F("--drift-bp", conv=int, **REQ),
                _F("--uncertainty-bp", conv=int, **REQ),
                _F("--result", choices=solcast_calibrations.RESULTS, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _STATION_FILTER,
            _F("--method", choices=solcast_calibrations.METHODS),
            _F("--result", choices=solcast_calibrations.RESULTS),
            _F("--status", choices=solcast_calibrations.CALIBRATION_STATUSES),
        ),
        get_one=solcast_calibrations.get_calibration,
        list_fn=solcast_calibrations.list_calibrations,
        status=(
            solcast_calibrations.set_calibration_status,
            solcast_calibrations.CALIBRATION_STATUSES,
            (_ON,),
        ),
    )
    _cf.register_group(
        sub,
        "solrun",
        "solar forecast run",
        "solcast_run",
        ["code", "station", "model_ref", "status", "valid_from", "valid_to"],
        add=(
            solcast_runs.add_run,
            (
                _F("code"),
                _STATION_REQ,
                _F("--model-ref", **REQ),
                _F("--model-version", **REQ),
                _F("--issued-at", **REQ),
                _F("--valid-from", **REQ),
                _F("--valid-to", **REQ),
                _F("--step-minutes", conv=int, **REQ),
                _F("--peak-ghi-milli", conv=int, **REQ),
                _F("--mean-ghi-milli", conv=int, **REQ),
                _F("--clear-sky-index-bp", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _STATION_FILTER,
            _F("--model-ref"),
            _F("--status", choices=solcast_runs.RUN_STATUSES),
        ),
        get_one=solcast_runs.get_run,
        list_fn=solcast_runs.list_runs,
        status=(
            solcast_runs.set_run_status,
            solcast_runs.RUN_STATUSES,
            (_ON,),
        ),
    )
    _cf.register_group(
        sub,
        "solscore",
        "forecast accuracy score",
        "solcast_score",
        ["code", "run", "station", "status", "mape_bp", "skill_bp", "grade"],
        add=(
            solcast_scores.add_score,
            (
                _F("code"),
                _RUN_REQ,
                _F("--scored-on", **REQ),
                _F("--sample-count", conv=int, **REQ),
                _F("--mae-milli", conv=int, **REQ),
                _F("--rmse-milli", conv=int, **REQ),
                _F("--bias-milli", conv=int, **REQ),
                _F("--mape-bp", conv=int, **REQ),
                _F("--skill-bp", conv=int, **REQ),
                _F("--coverage-bp", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _RUN_FILTER,
            _STATION_FILTER,
            _F("--status", choices=solcast_scores.SCORE_STATUSES),
        ),
        get_one=solcast_scores.get_score,
        list_fn=solcast_scores.list_scores,
        status=(
            solcast_scores.set_score_status,
            solcast_scores.SCORE_STATUSES,
            (_ON,),
        ),
    )
    _cf.register_group(
        sub,
        "solalert",
        "nowcast alert",
        "solcast_alert",
        ["code", "station", "kind", "severity", "status", "starts_at"],
        add=(
            solcast_alerts.add_alert,
            (
                _F("code"),
                _STATION_REQ,
                _F("--kind", choices=solcast_alerts.ALERT_KINDS, **REQ),
                _F("--severity", choices=solcast_alerts.SEVERITIES, **REQ),
                _F("--starts-at", **REQ),
                _F("--ends-at", **REQ),
                _F("--expected-change-bp", conv=int, **REQ),
                _F("--threshold-ghi-milli", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _STATION_FILTER,
            _F("--kind", choices=solcast_alerts.ALERT_KINDS),
            _F("--severity", choices=solcast_alerts.SEVERITIES),
            _F("--status", choices=solcast_alerts.ALERT_STATUSES),
        ),
        get_one=solcast_alerts.get_alert,
        list_fn=solcast_alerts.list_alerts,
        status=(
            solcast_alerts.set_alert_status,
            solcast_alerts.ALERT_STATUSES,
            (_ON,),
        ),
    )
