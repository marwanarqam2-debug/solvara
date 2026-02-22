"""Schema migration (version 88): solar forecasting network.

Version 87 is reserved by the parallel round; gaps are tolerated
until the rounds merge in order. This register is the operations
ledger for the irradiance sensor network that feeds solar
forecasting: a station fixes one forecasting-grade sensor (a
pyranometer, pyrheliometer, reference cell or sky imager) at one
site with its geometry, sampling interval and calibration cadence,
and only operates while a verified calibration covers it.
Calibrations record drift and uncertainty against a named
reference, expiring one station interval after they are taken.
Forecast runs are one model issue for one station over one valid
window, published second-person and never overlapping another
published run of the same model; accuracy scores close a run with
error statistics (MAE, RMSE, bias, MAPE, skill against
persistence, coverage) that must be mutually consistent, one live
score per run. Nowcast alerts raise a signed irradiance change
(ramp, cloud front, suspected soiling or sensor drift) over a
short window, acknowledged and then cleared second-person.

Distinct from weather observations (the measured resource record
itself, not the forecasting sensor fleet, its calibration state
or model skill), from telemetry (asset sensor streams), from
generation forecasting of plant output, and from soiling
measurement campaigns. Approval, calibration verification, run
publication, score verification and alert clearing are
second-person.
"""

from __future__ import annotations

LATEST_88_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        88,
        (
            """
            CREATE TABLE solcast_stations (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                sensor_kind TEXT NOT NULL CHECK (sensor_kind IN
                    ('pyranometer','pyrheliometer','reference_cell',
                     'sky_imager')),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                installed_on TEXT NOT NULL,
                calibration_interval_days INTEGER NOT NULL
                    CHECK (calibration_interval_days BETWEEN 30 AND 730),
                accuracy_class TEXT NOT NULL CHECK (accuracy_class IN
                    ('secondary','first_class','reference')),
                latitude_mdeg INTEGER NOT NULL
                    CHECK (latitude_mdeg BETWEEN -90000 AND 90000),
                longitude_mdeg INTEGER NOT NULL
                    CHECK (longitude_mdeg BETWEEN -180000 AND 180000),
                tilt_deg INTEGER NOT NULL
                    CHECK (tilt_deg BETWEEN 0 AND 90),
                azimuth_deg INTEGER NOT NULL
                    CHECK (azimuth_deg BETWEEN 0 AND 359),
                sample_interval_s INTEGER NOT NULL
                    CHECK (sample_interval_s BETWEEN 1 AND 3600),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                retired_by TEXT,
                retired_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (status NOT IN ('active','suspended')
                    OR approved_by IS NOT NULL),
                CHECK ((retired_by IS NULL) = (retired_on IS NULL)),
                CHECK ((status = 'retired') = (retired_by IS NOT NULL))
            )
            """,
            "CREATE INDEX solcast_stations_idx"
            " ON solcast_stations(site_id, sensor_kind, status)",
            "CREATE UNIQUE INDEX solcast_stations_live_idx"
            " ON solcast_stations(site_id, sensor_kind, tilt_deg,"
            " azimuth_deg) WHERE status <> 'retired'",
            """
            CREATE TABLE solcast_calibrations (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                station_id INTEGER NOT NULL
                    REFERENCES solcast_stations(id),
                method TEXT NOT NULL CHECK (method IN
                    ('laboratory','field','transfer')),
                calibrated_on TEXT NOT NULL,
                expires_on TEXT NOT NULL,
                reference_ref TEXT NOT NULL,
                drift_bp INTEGER NOT NULL
                    CHECK (drift_bp BETWEEN -2000 AND 2000),
                uncertainty_bp INTEGER NOT NULL
                    CHECK (uncertainty_bp BETWEEN 0 AND 2000),
                result TEXT NOT NULL CHECK (result IN
                    ('pass','conditional','fail')),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (expires_on > calibrated_on),
                CHECK (result <> 'pass' OR (drift_bp BETWEEN -500 AND 500
                    AND uncertainty_bp <= 300)),
                CHECK (result <> 'conditional'
                    OR drift_bp BETWEEN -1000 AND 1000),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX solcast_calibrations_idx"
            " ON solcast_calibrations(station_id, status, calibrated_on)",
            "CREATE UNIQUE INDEX solcast_calibrations_live_idx"
            " ON solcast_calibrations(station_id, calibrated_on)"
            " WHERE status <> 'void'",
            """
            CREATE TABLE solcast_runs (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                station_id INTEGER NOT NULL
                    REFERENCES solcast_stations(id),
                model_ref TEXT NOT NULL,
                model_version TEXT NOT NULL,
                issued_at TEXT NOT NULL,
                valid_from TEXT NOT NULL,
                valid_to TEXT NOT NULL,
                step_minutes INTEGER NOT NULL CHECK (step_minutes IN
                    (5, 15, 30, 60, 180, 360, 1440)),
                peak_ghi_milli INTEGER NOT NULL
                    CHECK (peak_ghi_milli BETWEEN 0 AND 1500000),
                mean_ghi_milli INTEGER NOT NULL
                    CHECK (mean_ghi_milli BETWEEN 0 AND 1500000),
                clear_sky_index_bp INTEGER NOT NULL
                    CHECK (clear_sky_index_bp BETWEEN 0 AND 12000),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','published','superseded','void')),
                created_by TEXT NOT NULL,
                published_by TEXT,
                published_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (valid_to > valid_from),
                CHECK (issued_at < valid_to),
                CHECK (mean_ghi_milli <= peak_ghi_milli),
                CHECK ((published_by IS NULL)
                    = (published_on IS NULL)),
                CHECK (status NOT IN ('published','superseded')
                    OR published_by IS NOT NULL)
            )
            """,
            "CREATE INDEX solcast_runs_idx" " ON solcast_runs(station_id, status, valid_from)",
            "CREATE INDEX solcast_runs_model_idx" " ON solcast_runs(station_id, model_ref, status)",
            """
            CREATE TABLE solcast_scores (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                run_id INTEGER NOT NULL REFERENCES solcast_runs(id),
                scored_on TEXT NOT NULL,
                sample_count INTEGER NOT NULL CHECK (sample_count > 0),
                mae_milli INTEGER NOT NULL CHECK (mae_milli >= 0),
                rmse_milli INTEGER NOT NULL CHECK (rmse_milli >= 0),
                bias_milli INTEGER NOT NULL
                    CHECK (bias_milli BETWEEN -1500000 AND 1500000),
                mape_bp INTEGER NOT NULL
                    CHECK (mape_bp BETWEEN 0 AND 20000),
                skill_bp INTEGER NOT NULL
                    CHECK (skill_bp BETWEEN -10000 AND 10000),
                coverage_bp INTEGER NOT NULL
                    CHECK (coverage_bp BETWEEN 0 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (rmse_milli >= mae_milli),
                CHECK (bias_milli BETWEEN -mae_milli AND mae_milli),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX solcast_scores_idx" " ON solcast_scores(run_id, status, scored_on)",
            "CREATE UNIQUE INDEX solcast_scores_live_idx"
            " ON solcast_scores(run_id) WHERE status <> 'void'",
            """
            CREATE TABLE solcast_alerts (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                station_id INTEGER NOT NULL
                    REFERENCES solcast_stations(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('ramp_down','ramp_up','cloud_front',
                     'soiling_suspect','sensor_drift')),
                severity TEXT NOT NULL CHECK (severity IN
                    ('minor','major','critical')),
                starts_at TEXT NOT NULL,
                ends_at TEXT NOT NULL,
                expected_change_bp INTEGER NOT NULL
                    CHECK (expected_change_bp BETWEEN -10000 AND 10000
                        AND expected_change_bp <> 0),
                threshold_ghi_milli INTEGER NOT NULL
                    CHECK (threshold_ghi_milli BETWEEN 0 AND 1500000),
                status TEXT NOT NULL CHECK (status IN
                    ('raised','acknowledged','cleared','void')),
                created_by TEXT NOT NULL,
                acknowledged_by TEXT,
                acknowledged_on TEXT,
                cleared_by TEXT,
                cleared_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_at > starts_at),
                CHECK ((acknowledged_by IS NULL)
                    = (acknowledged_on IS NULL)),
                CHECK ((cleared_by IS NULL) = (cleared_on IS NULL)),
                CHECK (status NOT IN ('acknowledged','cleared')
                    OR acknowledged_by IS NOT NULL),
                CHECK ((status = 'cleared') = (cleared_by IS NOT NULL))
            )
            """,
            "CREATE INDEX solcast_alerts_idx" " ON solcast_alerts(station_id, status, starts_at)",
            "CREATE INDEX solcast_alerts_open_idx"
            " ON solcast_alerts(status, severity, starts_at)",
        ),
    ),
)
