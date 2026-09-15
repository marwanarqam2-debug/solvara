"""Schema migrations (versions 57-57).

Split verbatim from ``migrations_latest_56_58`` so each module stays
small; the aggregator concatenates in version order and
the registry sequence is unchanged.
"""

from __future__ import annotations

LATEST_57_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        57,
        (
            """
            CREATE TABLE fpv_reservoirs (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('reservoir','lake','pond','quarry','tailings_dam',
                     'irrigation')),
                surface_area_m2 INTEGER NOT NULL CHECK (surface_area_m2 > 0),
                max_coverage_bp INTEGER NOT NULL
                    CHECK (max_coverage_bp BETWEEN 1 AND 10000),
                min_level_milli_m INTEGER NOT NULL
                    CHECK (min_level_milli_m >= 0),
                max_level_milli_m INTEGER NOT NULL
                    CHECK (max_level_milli_m > 0),
                max_depth_milli_m INTEGER NOT NULL
                    CHECK (max_depth_milli_m > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                commissioned_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (min_level_milli_m < max_level_milli_m)
            )
            """,
            "CREATE INDEX fpv_reservoirs_idx" " ON fpv_reservoirs(site_id, status)",
            """
            CREATE TABLE fpv_arrays (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                reservoir_id INTEGER NOT NULL REFERENCES fpv_reservoirs(id),
                name TEXT NOT NULL,
                module_count INTEGER NOT NULL CHECK (module_count > 0),
                module_rated_w INTEGER NOT NULL CHECK (module_rated_w > 0),
                float_count INTEGER NOT NULL CHECK (float_count > 0),
                footprint_m2 INTEGER NOT NULL CHECK (footprint_m2 > 0),
                tilt_tenths_deg INTEGER NOT NULL
                    CHECK (tilt_tenths_deg BETWEEN 0 AND 600),
                azimuth_deg INTEGER NOT NULL
                    CHECK (azimuth_deg BETWEEN 0 AND 359),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX fpv_arrays_idx" " ON fpv_arrays(reservoir_id, status)",
            """
            CREATE TABLE fpv_moorings (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                array_id INTEGER NOT NULL REFERENCES fpv_arrays(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('anchor_line','elastic_line','pile','shore_line')),
                anchor_type TEXT NOT NULL CHECK (anchor_type IN
                    ('deadweight','screw','drag_embedment','pile','shore')),
                rated_load_milli_kn INTEGER NOT NULL
                    CHECK (rated_load_milli_kn > 0),
                line_length_milli_m INTEGER NOT NULL
                    CHECK (line_length_milli_m > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX fpv_moorings_idx ON fpv_moorings(array_id, status)",
            """
            CREATE TABLE fpv_inverters (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                array_id INTEGER NOT NULL REFERENCES fpv_arrays(id),
                name TEXT NOT NULL,
                rated_power_w INTEGER NOT NULL CHECK (rated_power_w > 0),
                max_dc_voltage_v INTEGER NOT NULL
                    CHECK (max_dc_voltage_v > 0),
                efficiency_bp INTEGER NOT NULL
                    CHECK (efficiency_bp BETWEEN 5000 AND 10000),
                platform TEXT NOT NULL CHECK (platform IN
                    ('central_float','string_float','shore')),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX fpv_inverters_idx" " ON fpv_inverters(array_id, status)",
            """
            CREATE TABLE fpv_water_levels (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                reservoir_id INTEGER NOT NULL REFERENCES fpv_reservoirs(id),
                recorded_on TEXT NOT NULL,
                level_milli_m INTEGER NOT NULL CHECK (level_milli_m >= 0),
                temperature_tenths_c INTEGER NOT NULL
                    CHECK (temperature_tenths_c BETWEEN -100 AND 600),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified') = (verified_by IS NOT NULL)),
                CHECK (verified_on IS NULL OR verified_on >= recorded_on)
            )
            """,
            "CREATE INDEX fpv_water_levels_idx"
            " ON fpv_water_levels(reservoir_id, status, recorded_on)",
            "CREATE UNIQUE INDEX fpv_water_levels_day_idx"
            " ON fpv_water_levels(reservoir_id, recorded_on)"
            " WHERE status != 'void'",
            """
            CREATE TABLE fpv_biofouling (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                array_id INTEGER NOT NULL REFERENCES fpv_arrays(id),
                observed_on TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('algae','biofilm','mussels','weed','debris')),
                coverage_bp INTEGER NOT NULL
                    CHECK (coverage_bp BETWEEN 1 AND 10000),
                severity TEXT NOT NULL CHECK (severity IN
                    ('minor','major','critical')),
                status TEXT NOT NULL CHECK (status IN
                    ('reported','investigating','cleaning','cleared',
                     'closed')),
                created_by TEXT NOT NULL,
                closed_by TEXT,
                closed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((closed_by IS NULL) = (closed_on IS NULL)),
                CHECK ((status = 'closed') = (closed_by IS NOT NULL)),
                CHECK (closed_on IS NULL OR closed_on >= observed_on)
            )
            """,
            "CREATE INDEX fpv_biofouling_idx" " ON fpv_biofouling(array_id, status, observed_on)",
            """
            CREATE TABLE fpv_boats (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                reservoir_id INTEGER NOT NULL REFERENCES fpv_reservoirs(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('workboat','catamaran','barge','rib')),
                crew_capacity INTEGER NOT NULL CHECK (crew_capacity > 0),
                max_wave_tenths_m INTEGER NOT NULL
                    CHECK (max_wave_tenths_m >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX fpv_boats_idx ON fpv_boats(reservoir_id, status)",
            """
            CREATE TABLE fpv_boat_trips (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                boat_id INTEGER NOT NULL REFERENCES fpv_boats(id),
                array_id INTEGER REFERENCES fpv_arrays(id),
                biofouling_id INTEGER REFERENCES fpv_biofouling(id),
                purpose TEXT NOT NULL CHECK (purpose IN
                    ('inspection','cleaning','repair','survey')),
                trip_on TEXT NOT NULL,
                crew_count INTEGER NOT NULL CHECK (crew_count > 0),
                wave_tenths_m INTEGER NOT NULL CHECK (wave_tenths_m >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','completed','cancelled')),
                created_by TEXT NOT NULL,
                completed_by TEXT,
                completed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (biofouling_id IS NULL OR array_id IS NOT NULL),
                CHECK ((completed_by IS NULL) = (completed_on IS NULL)),
                CHECK ((status = 'completed')
                    = (completed_by IS NOT NULL)),
                CHECK (completed_on IS NULL OR completed_on >= trip_on)
            )
            """,
            "CREATE INDEX fpv_boat_trips_boat_idx" " ON fpv_boat_trips(boat_id, status, trip_on)",
            "CREATE INDEX fpv_boat_trips_array_idx" " ON fpv_boat_trips(array_id, status, trip_on)",
            """
            CREATE TABLE fpv_mooring_inspections (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                mooring_id INTEGER NOT NULL REFERENCES fpv_moorings(id),
                inspected_on TEXT NOT NULL,
                tension_milli_kn INTEGER NOT NULL
                    CHECK (tension_milli_kn >= 0),
                wear_bp INTEGER NOT NULL CHECK (wear_bp BETWEEN 0 AND 10000),
                result TEXT NOT NULL CHECK (result IN ('pass','fail')),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified') = (verified_by IS NOT NULL)),
                CHECK (verified_on IS NULL OR verified_on >= inspected_on)
            )
            """,
            "CREATE INDEX fpv_mooring_inspections_idx"
            " ON fpv_mooring_inspections(mooring_id, status, inspected_on)",
            """
            CREATE TABLE fpv_generation (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                array_id INTEGER NOT NULL REFERENCES fpv_arrays(id),
                period_on TEXT NOT NULL,
                generated_wh INTEGER NOT NULL CHECK (generated_wh >= 0),
                exported_wh INTEGER NOT NULL CHECK (exported_wh >= 0),
                irradiation_wh_m2 INTEGER NOT NULL
                    CHECK (irradiation_wh_m2 >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','locked')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (exported_wh <= generated_wh),
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK ((status = 'draft') = (confirmed_by IS NULL)),
                CHECK (confirmed_on IS NULL OR confirmed_on >= period_on)
            )
            """,
            "CREATE INDEX fpv_generation_idx" " ON fpv_generation(array_id, status, period_on)",
            "CREATE UNIQUE INDEX fpv_generation_day_idx" " ON fpv_generation(array_id, period_on)",
        ),
    ),
)
