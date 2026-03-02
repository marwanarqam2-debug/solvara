"""Schema migration (version 89): CSP tower receiver operations.

Depth under the existing concentrated-solar register, not a second
plant register: ``csp_plants``/``heliostat_fields``/``csp_receivers``
already fix the plant, its aggregate mirror field and the receiver
rating. This layer fixes the tower itself (structure height,
receiver elevation, aim-point count, design and limiting flux, and
the calibration / thermal-stress cadences every child record is
judged against), then the three operating ledgers a tower plant
actually runs on: per-heliostat pointing calibrations (one named
mirror, its azimuth/elevation error and correction, expiring one
tower interval out), receiver thermal-stress checks (one panel,
peak and delta temperature, strain and cycle count against the
allowable, with a derived next-due date), and flux maps (one
measured aim strategy: DNI, peak/mean flux, uniformity and
spillage, never above the tower flux limit on a pass). A tower
only operates under a verified passing flux map and stress check
covering the date; approval, verification and retirement are
second-person. Distinct from mirror washing/reflectivity (field
cleanliness), thermal dispatch/storage (heat movement) and plant
output records.
"""

from __future__ import annotations

LATEST_89_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        89,
        (
            """
            CREATE TABLE cspt_towers (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES csp_plants(id),
                field_id INTEGER NOT NULL
                    REFERENCES heliostat_fields(id),
                receiver_id INTEGER NOT NULL
                    REFERENCES csp_receivers(id),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                commissioned_on TEXT NOT NULL,
                height_m INTEGER NOT NULL
                    CHECK (height_m BETWEEN 20 AND 400),
                receiver_elevation_m INTEGER NOT NULL
                    CHECK (receiver_elevation_m BETWEEN 10 AND 400),
                aim_point_count INTEGER NOT NULL
                    CHECK (aim_point_count BETWEEN 1 AND 500),
                design_flux_kw_m2 INTEGER NOT NULL
                    CHECK (design_flux_kw_m2 BETWEEN 50 AND 2000),
                max_flux_kw_m2 INTEGER NOT NULL
                    CHECK (max_flux_kw_m2 BETWEEN 50 AND 2500),
                calibration_interval_days INTEGER NOT NULL
                    CHECK (calibration_interval_days BETWEEN 7 AND 730),
                stress_interval_days INTEGER NOT NULL
                    CHECK (stress_interval_days BETWEEN 7 AND 730),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                retired_by TEXT,
                retired_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (receiver_elevation_m <= height_m),
                CHECK (max_flux_kw_m2 >= design_flux_kw_m2),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (status NOT IN ('active','suspended')
                    OR approved_by IS NOT NULL),
                CHECK ((retired_by IS NULL) = (retired_on IS NULL)),
                CHECK ((status = 'retired') = (retired_by IS NOT NULL))
            )
            """,
            "CREATE INDEX cspt_towers_idx" " ON cspt_towers(plant_id, status)",
            "CREATE UNIQUE INDEX cspt_towers_receiver_live_idx"
            " ON cspt_towers(receiver_id) WHERE status <> 'retired'",
            """
            CREATE TABLE cspt_calibrations (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                tower_id INTEGER NOT NULL REFERENCES cspt_towers(id),
                heliostat_ref TEXT NOT NULL,
                method TEXT NOT NULL CHECK (method IN
                    ('beam_target','camera','encoder','inclinometer')),
                calibrated_on TEXT NOT NULL,
                expires_on TEXT NOT NULL,
                azimuth_error_mdeg INTEGER NOT NULL
                    CHECK (azimuth_error_mdeg BETWEEN -5000 AND 5000),
                elevation_error_mdeg INTEGER NOT NULL
                    CHECK (elevation_error_mdeg BETWEEN -5000 AND 5000),
                correction_bp INTEGER NOT NULL
                    CHECK (correction_bp BETWEEN 0 AND 10000),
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
                CHECK (result <> 'pass' OR (correction_bp >= 9000
                    AND azimuth_error_mdeg BETWEEN -250 AND 250
                    AND elevation_error_mdeg BETWEEN -250 AND 250)),
                CHECK (result <> 'conditional'
                    OR (azimuth_error_mdeg BETWEEN -750 AND 750
                    AND elevation_error_mdeg BETWEEN -750 AND 750)),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX cspt_calibrations_idx"
            " ON cspt_calibrations(tower_id, status, calibrated_on)",
            "CREATE UNIQUE INDEX cspt_calibrations_live_idx"
            " ON cspt_calibrations(tower_id, heliostat_ref,"
            " calibrated_on) WHERE status <> 'void'",
            """
            CREATE TABLE cspt_stress_checks (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                tower_id INTEGER NOT NULL REFERENCES cspt_towers(id),
                panel_ref TEXT NOT NULL,
                method TEXT NOT NULL CHECK (method IN
                    ('thermography','strain_gauge','ultrasonic',
                     'visual')),
                checked_on TEXT NOT NULL,
                next_due_on TEXT NOT NULL,
                peak_temp_tenths_c INTEGER NOT NULL
                    CHECK (peak_temp_tenths_c BETWEEN 0 AND 12000),
                delta_temp_tenths_c INTEGER NOT NULL
                    CHECK (delta_temp_tenths_c BETWEEN 0 AND 8000),
                strain_micro INTEGER NOT NULL
                    CHECK (strain_micro BETWEEN 0 AND 20000),
                allowable_strain_micro INTEGER NOT NULL
                    CHECK (allowable_strain_micro BETWEEN 1 AND 20000),
                cycle_count INTEGER NOT NULL
                    CHECK (cycle_count >= 0),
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
                CHECK (next_due_on > checked_on),
                CHECK (result <> 'pass'
                    OR strain_micro * 10 <= allowable_strain_micro * 8),
                CHECK (result <> 'conditional'
                    OR strain_micro <= allowable_strain_micro),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX cspt_stress_checks_idx"
            " ON cspt_stress_checks(tower_id, status, checked_on)",
            "CREATE UNIQUE INDEX cspt_stress_checks_live_idx"
            " ON cspt_stress_checks(tower_id, panel_ref, checked_on)"
            " WHERE status <> 'void'",
            """
            CREATE TABLE cspt_flux_maps (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                tower_id INTEGER NOT NULL REFERENCES cspt_towers(id),
                mapped_on TEXT NOT NULL,
                expires_on TEXT NOT NULL,
                dni_w_m2 INTEGER NOT NULL
                    CHECK (dni_w_m2 BETWEEN 1 AND 1500),
                peak_flux_kw_m2 INTEGER NOT NULL
                    CHECK (peak_flux_kw_m2 BETWEEN 1 AND 2500),
                mean_flux_kw_m2 INTEGER NOT NULL
                    CHECK (mean_flux_kw_m2 BETWEEN 1 AND 2500),
                uniformity_bp INTEGER NOT NULL
                    CHECK (uniformity_bp BETWEEN 0 AND 10000),
                spillage_bp INTEGER NOT NULL
                    CHECK (spillage_bp BETWEEN 0 AND 10000),
                aim_points_used INTEGER NOT NULL
                    CHECK (aim_points_used BETWEEN 1 AND 500),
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
                CHECK (expires_on > mapped_on),
                CHECK (mean_flux_kw_m2 <= peak_flux_kw_m2),
                CHECK (result <> 'pass' OR (uniformity_bp >= 7000
                    AND spillage_bp <= 1000)),
                CHECK (result <> 'conditional'
                    OR spillage_bp <= 2500),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX cspt_flux_maps_idx" " ON cspt_flux_maps(tower_id, status, mapped_on)",
            "CREATE UNIQUE INDEX cspt_flux_maps_live_idx"
            " ON cspt_flux_maps(tower_id, mapped_on)"
            " WHERE status <> 'void'",
        ),
    ),
)
