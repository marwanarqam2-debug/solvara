"""Schema migration version 43, second half.

Split verbatim from ``migrations_recent_43_45`` so each module stays
small; the aggregator concatenates the statement halves
in original order and the registry sequence is unchanged.
"""

from __future__ import annotations

RECENT_43_B_STATEMENTS: tuple[str, ...] = (
    """
            CREATE TABLE thermal_dispatches (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES csp_plants(id),
                storage_id INTEGER NOT NULL
                    REFERENCES thermal_storage_units(id),
                receiver_id INTEGER REFERENCES csp_receivers(id),
                mode TEXT NOT NULL CHECK (mode IN ('charge','discharge')),
                starts_at TEXT NOT NULL,
                ends_at TEXT NOT NULL,
                thermal_wh INTEGER NOT NULL CHECK (thermal_wh > 0),
                electric_wh INTEGER NOT NULL CHECK (electric_wh >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','approved','executed','cancelled')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                executed_by TEXT,
                executed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_at > starts_at),
                CHECK (mode != 'charge' OR electric_wh = 0),
                CHECK (mode != 'discharge'
                    OR (electric_wh > 0 AND electric_wh <= thermal_wh)),
                CHECK (status NOT IN ('approved','executed')
                    OR approved_by IS NOT NULL),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK ((status = 'executed') = (executed_by IS NOT NULL)),
                CHECK ((executed_by IS NULL) = (executed_on IS NULL)),
                CHECK (executed_on IS NULL OR executed_on >= approved_on)
            )
            """,
    "CREATE INDEX thermal_dispatches_storage_idx"
    " ON thermal_dispatches(storage_id, status, starts_at)",
    "CREATE INDEX thermal_dispatches_plant_idx"
    " ON thermal_dispatches(plant_id, status, starts_at)",
    """
            CREATE TABLE mirror_washes (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                field_id INTEGER NOT NULL REFERENCES heliostat_fields(id),
                method TEXT NOT NULL CHECK (method IN
                    ('wet','dry','robotic_wet','robotic_dry','manual')),
                planned_mirrors INTEGER NOT NULL
                    CHECK (planned_mirrors > 0),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','approved','in_progress','completed',
                     'cancelled')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                completed_by TEXT,
                completed_on TEXT,
                washed_mirrors INTEGER CHECK (washed_mirrors > 0),
                water_milli_l INTEGER CHECK (water_milli_l >= 0),
                cost_cents INTEGER CHECK (cost_cents >= 0),
                reflectivity_before_bp INTEGER
                    CHECK (reflectivity_before_bp BETWEEN 0 AND 10000),
                reflectivity_after_bp INTEGER
                    CHECK (reflectivity_after_bp BETWEEN 0 AND 10000),
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on >= starts_on),
                CHECK (planned_mirrors > 0),
                CHECK (status IN ('draft','cancelled')
                    OR approved_by IS NOT NULL),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK ((status = 'completed')
                    = (completed_by IS NOT NULL)),
                CHECK ((completed_by IS NULL) = (completed_on IS NULL)),
                CHECK ((status = 'completed')
                    = (washed_mirrors IS NOT NULL)),
                CHECK ((washed_mirrors IS NULL)
                    = (water_milli_l IS NULL)),
                CHECK ((washed_mirrors IS NULL) = (cost_cents IS NULL)),
                CHECK ((washed_mirrors IS NULL)
                    = (reflectivity_before_bp IS NULL)),
                CHECK ((washed_mirrors IS NULL)
                    = (reflectivity_after_bp IS NULL)),
                CHECK (washed_mirrors IS NULL
                    OR washed_mirrors <= planned_mirrors),
                CHECK (method NOT IN ('dry','robotic_dry')
                    OR water_milli_l IS NULL OR water_milli_l = 0),
                CHECK (method NOT IN ('wet','robotic_wet')
                    OR water_milli_l IS NULL OR water_milli_l > 0),
                CHECK (reflectivity_after_bp IS NULL
                    OR reflectivity_after_bp >= reflectivity_before_bp),
                CHECK (completed_on IS NULL
                    OR completed_on >= starts_on)
            )
            """,
    "CREATE INDEX mirror_washes_field_idx" " ON mirror_washes(field_id, status, starts_on)",
    """
            CREATE TABLE reflectivity_readings (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                field_id INTEGER NOT NULL REFERENCES heliostat_fields(id),
                recorded_on TEXT NOT NULL,
                measured_bp INTEGER NOT NULL
                    CHECK (measured_bp BETWEEN 0 AND 10000),
                sample_count INTEGER NOT NULL CHECK (sample_count > 0),
                method TEXT NOT NULL CHECK (method IN
                    ('portable_reflectometer','lab_sample',
                     'visual_estimate')),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status = 'verified') = (verified_by IS NOT NULL)),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK (verified_on IS NULL
                    OR verified_on >= recorded_on)
            )
            """,
    "CREATE INDEX reflectivity_readings_field_idx"
    " ON reflectivity_readings(field_id, status, recorded_on)",
    """
            CREATE TABLE csp_output_records (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES csp_plants(id),
                period_on TEXT NOT NULL,
                solar_thermal_wh INTEGER NOT NULL
                    CHECK (solar_thermal_wh > 0),
                electric_wh INTEGER NOT NULL CHECK (electric_wh >= 0),
                auxiliary_wh INTEGER NOT NULL
                    CHECK (auxiliary_wh >= 0),
                operating_minutes INTEGER NOT NULL
                    CHECK (operating_minutes BETWEEN 0 AND 1440),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','locked','void')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (electric_wh <= solar_thermal_wh),
                CHECK (status NOT IN ('confirmed','locked')
                    OR confirmed_by IS NOT NULL),
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK (confirmed_on IS NULL
                    OR confirmed_on >= period_on)
            )
            """,
    "CREATE INDEX csp_output_records_plant_idx"
    " ON csp_output_records(plant_id, status, period_on)",
)
