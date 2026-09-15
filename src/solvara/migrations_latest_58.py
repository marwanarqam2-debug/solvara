"""Schema migrations (version 58), split from ``migrations_latest_56_58``.

Append-only and verbatim: round 96 moved these versions out of
the >500-line ``migrations_latest_56_58`` module without editing a statement;
``migrations_latest_56_58`` concatenates them back in version order.
"""

from __future__ import annotations

from solvara.migrations_latest_58b import LATEST_58_B_STATEMENTS

_LATEST_58_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        58,
        (
            """
            CREATE TABLE des_plants (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('seawater_ro','brackish_ro','thermal_med',
                     'thermal_msf','electrodialysis')),
                feed_source TEXT NOT NULL CHECK (feed_source IN
                    ('sea','estuary','borehole','river','wastewater')),
                design_capacity_m3_day INTEGER NOT NULL
                    CHECK (design_capacity_m3_day > 0),
                recovery_target_bp INTEGER NOT NULL
                    CHECK (recovery_target_bp BETWEEN 1 AND 9500),
                sec_target_milli_kwh_m3 INTEGER NOT NULL
                    CHECK (sec_target_milli_kwh_m3 > 0),
                max_brine_salinity_mg_l INTEGER NOT NULL
                    CHECK (max_brine_salinity_mg_l > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                commissioned_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX des_plants_idx ON des_plants(site_id, status)",
            """
            CREATE TABLE des_trains (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES des_plants(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('ro','nf','med','msf','edr')),
                capacity_m3_day INTEGER NOT NULL
                    CHECK (capacity_m3_day > 0),
                vessel_count INTEGER NOT NULL CHECK (vessel_count > 0),
                max_pressure_milli_bar INTEGER NOT NULL
                    CHECK (max_pressure_milli_bar > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX des_trains_idx ON des_trains(plant_id, status)",
            """
            CREATE TABLE des_membranes (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                train_id INTEGER NOT NULL REFERENCES des_trains(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('spiral_wound','hollow_fiber','plate_frame',
                     'tubular')),
                element_count INTEGER NOT NULL CHECK (element_count > 0),
                area_milli_m2 INTEGER NOT NULL CHECK (area_milli_m2 > 0),
                installed_on TEXT NOT NULL,
                design_life_months INTEGER NOT NULL
                    CHECK (design_life_months > 0),
                max_pressure_milli_bar INTEGER NOT NULL
                    CHECK (max_pressure_milli_bar > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX des_membranes_idx ON des_membranes(train_id, status)",
            """
            CREATE TABLE des_cleanings (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                membrane_id INTEGER NOT NULL REFERENCES des_membranes(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('cip','backwash','chemical','flush')),
                planned_on TEXT NOT NULL,
                chemical TEXT NOT NULL DEFAULT '',
                flux_recovery_bp INTEGER
                    CHECK (flux_recovery_bp IS NULL
                           OR flux_recovery_bp BETWEEN 0 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','in_progress','completed','cancelled')),
                created_by TEXT NOT NULL,
                completed_by TEXT,
                completed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((completed_by IS NULL) = (completed_on IS NULL)),
                CHECK ((status = 'completed')
                    = (completed_by IS NOT NULL)),
                CHECK (completed_on IS NULL OR completed_on >= planned_on),
                CHECK (flux_recovery_bp IS NULL OR status = 'completed')
            )
            """,
            "CREATE INDEX des_cleanings_idx" " ON des_cleanings(membrane_id, status, planned_on)",
            """
            CREATE TABLE des_intakes (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES des_plants(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('open_ocean','subsurface','beach_well','estuary',
                     'riverside')),
                max_flow_m3_day INTEGER NOT NULL
                    CHECK (max_flow_m3_day > 0),
                screen_tenths_mm INTEGER NOT NULL
                    CHECK (screen_tenths_mm > 0),
                depth_milli_m INTEGER NOT NULL CHECK (depth_milli_m >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX des_intakes_idx ON des_intakes(plant_id, status)",
            """
            CREATE TABLE des_outfalls (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES des_plants(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('diffuser','single_port','channel',
                     'evaporation_pond','deep_well')),
                max_brine_m3_day INTEGER NOT NULL
                    CHECK (max_brine_m3_day > 0),
                diffuser_ports INTEGER NOT NULL
                    CHECK (diffuser_ports >= 0),
                min_dilution_tenths INTEGER NOT NULL
                    CHECK (min_dilution_tenths > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (kind != 'diffuser' OR diffuser_ports > 0)
            )
            """,
            "CREATE INDEX des_outfalls_idx ON des_outfalls(plant_id, status)",
            """
            CREATE TABLE des_brine (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES des_plants(id),
                outfall_id INTEGER NOT NULL REFERENCES des_outfalls(id),
                disposed_on TEXT NOT NULL,
                volume_milli_m3 INTEGER NOT NULL
                    CHECK (volume_milli_m3 > 0),
                salinity_mg_l INTEGER NOT NULL CHECK (salinity_mg_l >= 0),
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
                CHECK (verified_on IS NULL OR verified_on >= disposed_on)
            )
            """,
            "CREATE INDEX des_brine_idx" " ON des_brine(plant_id, status, disposed_on)",
            "CREATE INDEX des_brine_outfall_idx" " ON des_brine(outfall_id, status, disposed_on)",
            """
            CREATE TABLE des_tanks (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES des_plants(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('product','permeate','feed','brine')),
                capacity_milli_m3 INTEGER NOT NULL
                    CHECK (capacity_milli_m3 > 0),
                level_milli_m3 INTEGER NOT NULL DEFAULT 0
                    CHECK (level_milli_m3 >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (level_milli_m3 <= capacity_milli_m3)
            )
            """,
            *LATEST_58_B_STATEMENTS,
        ),
    ),
)

LATEST_58_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = _LATEST_58_MIGRATIONS
