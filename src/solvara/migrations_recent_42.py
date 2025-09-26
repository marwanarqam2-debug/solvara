"""Schema migrations (version 42), split from ``migrations_recent_40_42``.

Append-only and verbatim: round 96 moved these versions out of
the >500-line ``migrations_recent_40_42`` module without editing a statement;
``migrations_recent_40_42`` concatenates them back in version order.
"""

from __future__ import annotations

RECENT_42_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        42,
        (
            """
            CREATE TABLE tidal_devices (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                asset_id INTEGER REFERENCES assets(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('tidal_turbine','wave_point_absorber',
                     'wave_oscillating_column','wave_attenuator')),
                rated_power_w INTEGER NOT NULL
                    CHECK (rated_power_w > 0),
                dimension_milli_m INTEGER NOT NULL
                    CHECK (dimension_milli_m > 0),
                depth_milli_m INTEGER NOT NULL
                    CHECK (depth_milli_m > 0),
                min_resource_milli INTEGER NOT NULL
                    CHECK (min_resource_milli > 0),
                rated_resource_milli INTEGER NOT NULL
                    CHECK (rated_resource_milli > 0),
                max_resource_milli INTEGER NOT NULL
                    CHECK (max_resource_milli > 0),
                availability_target_bp INTEGER NOT NULL
                    CHECK (availability_target_bp BETWEEN 1 AND 10000),
                cleaning_trigger_bp INTEGER NOT NULL
                    CHECK (cleaning_trigger_bp BETWEEN 1 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (min_resource_milli < rated_resource_milli),
                CHECK (rated_resource_milli <= max_resource_milli)
            )
            """,
            "CREATE INDEX tidal_devices_site_idx" " ON tidal_devices(site_id, status, kind)",
            """
            CREATE TABLE tidal_cables (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                device_id INTEGER NOT NULL
                    REFERENCES tidal_devices(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('export_cable','array_cable','mooring_line',
                     'umbilical')),
                length_milli_m INTEGER NOT NULL
                    CHECK (length_milli_m > 0),
                voltage_milli_kv INTEGER NOT NULL
                    CHECK (voltage_milli_kv >= 0),
                burial_milli_m INTEGER NOT NULL
                    CHECK (burial_milli_m >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','faulted','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (kind != 'mooring_line'
                    OR voltage_milli_kv = 0),
                CHECK (kind = 'mooring_line'
                    OR voltage_milli_kv > 0),
                CHECK (kind != 'mooring_line'
                    OR burial_milli_m = 0)
            )
            """,
            "CREATE INDEX tidal_cables_device_idx" " ON tidal_cables(device_id, status, kind)",
            """
            CREATE TABLE tidal_windows (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                device_id INTEGER NOT NULL
                    REFERENCES tidal_devices(id),
                phase TEXT NOT NULL CHECK (phase IN
                    ('flood','ebb','high_slack','low_slack')),
                regime TEXT NOT NULL CHECK (regime IN
                    ('spring','neap','mean')),
                starts_at TEXT NOT NULL,
                ends_at TEXT NOT NULL,
                predicted_resource_milli INTEGER NOT NULL
                    CHECK (predicted_resource_milli >= 0),
                predicted_energy_wh INTEGER NOT NULL
                    CHECK (predicted_energy_wh >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('open','closed','cancelled')),
                created_by TEXT NOT NULL,
                closed_by TEXT,
                closed_on TEXT,
                actual_resource_milli INTEGER
                    CHECK (actual_resource_milli >= 0),
                actual_energy_wh INTEGER
                    CHECK (actual_energy_wh >= 0),
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_at > starts_at),
                CHECK ((status = 'closed')
                    = (closed_by IS NOT NULL)),
                CHECK ((closed_by IS NULL) = (closed_on IS NULL)),
                CHECK ((status = 'closed')
                    = (actual_energy_wh IS NOT NULL)),
                CHECK ((actual_energy_wh IS NULL)
                    = (actual_resource_milli IS NULL))
            )
            """,
            "CREATE INDEX tidal_windows_device_idx"
            " ON tidal_windows(device_id, status, starts_at)",
            """
            CREATE TABLE tidal_output (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                device_id INTEGER NOT NULL
                    REFERENCES tidal_devices(id),
                window_id INTEGER REFERENCES tidal_windows(id),
                period_start TEXT NOT NULL,
                period_end TEXT NOT NULL,
                gross_energy_wh INTEGER NOT NULL
                    CHECK (gross_energy_wh >= 0),
                parasitic_energy_wh INTEGER NOT NULL
                    CHECK (parasitic_energy_wh >= 0),
                available_minutes INTEGER NOT NULL
                    CHECK (available_minutes >= 0),
                resource_minutes INTEGER NOT NULL
                    CHECK (resource_minutes >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (period_end > period_start),
                CHECK (parasitic_energy_wh <= gross_energy_wh),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL)),
                CHECK ((verified_by IS NULL)
                    = (verified_on IS NULL))
            )
            """,
            "CREATE INDEX tidal_output_device_idx"
            " ON tidal_output(device_id, status, period_start)",
            """
            CREATE TABLE subsea_inspections (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                device_id INTEGER NOT NULL
                    REFERENCES tidal_devices(id),
                cable_id INTEGER REFERENCES tidal_cables(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('mooring','cable','connector','foundation',
                     'scour','device')),
                method TEXT NOT NULL CHECK (method IN
                    ('rov','diver','sonar','visual')),
                scheduled_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('scheduled','completed','cancelled')),
                created_by TEXT NOT NULL,
                completed_by TEXT,
                completed_on TEXT,
                result TEXT CHECK (result IN
                    ('pass','attention','fail')),
                marine_growth_bp INTEGER
                    CHECK (marine_growth_bp BETWEEN 0 AND 10000),
                exposure_milli_m INTEGER
                    CHECK (exposure_milli_m >= 0),
                next_due_on TEXT,
                finding TEXT NOT NULL DEFAULT '',
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status = 'completed')
                    = (completed_by IS NOT NULL)),
                CHECK ((completed_by IS NULL)
                    = (completed_on IS NULL)),
                CHECK ((status = 'completed')
                    = (result IS NOT NULL)),
                CHECK ((result IS NULL)
                    = (marine_growth_bp IS NULL)),
                CHECK ((result IS NULL)
                    = (exposure_milli_m IS NULL)),
                CHECK ((result IS NULL) = (next_due_on IS NULL)),
                CHECK (completed_on IS NULL
                    OR completed_on >= scheduled_on),
                CHECK (next_due_on IS NULL
                    OR next_due_on > completed_on),
                CHECK (result IS NULL OR result = 'pass'
                    OR finding != '')
            )
            """,
            "CREATE INDEX subsea_inspections_device_idx"
            " ON subsea_inspections(device_id, status, scheduled_on)",
            "CREATE INDEX subsea_inspections_cable_idx"
            " ON subsea_inspections(cable_id, status, scheduled_on)",
            """
            CREATE TABLE marine_cleanings (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                device_id INTEGER NOT NULL
                    REFERENCES tidal_devices(id),
                method TEXT NOT NULL CHECK (method IN
                    ('rov_brush','diver_manual','water_jet')),
                planned_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('planned','approved','completed','cancelled')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                completed_by TEXT,
                completed_on TEXT,
                growth_before_bp INTEGER
                    CHECK (growth_before_bp BETWEEN 0 AND 10000),
                growth_after_bp INTEGER
                    CHECK (growth_after_bp BETWEEN 0 AND 10000),
                removed_mass_grams INTEGER
                    CHECK (removed_mass_grams >= 0),
                cost_cents INTEGER CHECK (cost_cents >= 0),
                downtime_minutes INTEGER
                    CHECK (downtime_minutes >= 0),
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (status = 'planned' OR status = 'cancelled'
                    OR approved_by IS NOT NULL),
                CHECK ((approved_by IS NULL)
                    = (approved_on IS NULL)),
                CHECK ((status = 'completed')
                    = (completed_by IS NOT NULL)),
                CHECK ((completed_by IS NULL)
                    = (completed_on IS NULL)),
                CHECK ((status = 'completed')
                    = (growth_before_bp IS NOT NULL)),
                CHECK ((growth_before_bp IS NULL)
                    = (growth_after_bp IS NULL)),
                CHECK ((growth_before_bp IS NULL)
                    = (removed_mass_grams IS NULL)),
                CHECK ((growth_before_bp IS NULL)
                    = (cost_cents IS NULL)),
                CHECK ((growth_before_bp IS NULL)
                    = (downtime_minutes IS NULL)),
                CHECK (growth_after_bp IS NULL
                    OR growth_after_bp <= growth_before_bp),
                CHECK (approved_on IS NULL
                    OR completed_on IS NULL
                    OR approved_on <= completed_on),
                CHECK (completed_on IS NULL
                    OR completed_on >= planned_on)
            )
            """,
            "CREATE INDEX marine_cleanings_device_idx"
            " ON marine_cleanings(device_id, status, planned_on)",
        ),
    ),
)
