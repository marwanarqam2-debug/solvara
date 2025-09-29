"""Schema migrations (version 58), split from ``migrations_latest_56_58``.

Append-only and verbatim: round 96 moved these versions out of
the >500-line ``migrations_latest_56_58`` module without editing a statement;
``migrations_latest_56_58`` concatenates them back in version order.
"""

from __future__ import annotations

LATEST_58_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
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
            "CREATE INDEX des_tanks_idx ON des_tanks(plant_id, status)",
            """
            CREATE TABLE des_tank_moves (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                tank_id INTEGER NOT NULL REFERENCES des_tanks(id),
                kind TEXT NOT NULL CHECK (kind IN ('fill','draw')),
                quantity_milli_m3 INTEGER NOT NULL
                    CHECK (quantity_milli_m3 > 0),
                occurred_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','void')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK ((status = 'confirmed')
                    = (confirmed_by IS NOT NULL)),
                CHECK (confirmed_on IS NULL OR confirmed_on >= occurred_on)
            )
            """,
            "CREATE INDEX des_tank_moves_idx" " ON des_tank_moves(tank_id, status, occurred_on)",
            """
            CREATE TABLE des_energy_links (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES des_plants(id),
                name TEXT NOT NULL,
                source TEXT NOT NULL CHECK (source IN
                    ('solar_pv','wind','csp','battery','grid','hybrid')),
                contracted_power_w INTEGER NOT NULL
                    CHECK (contracted_power_w > 0),
                max_daily_energy_wh INTEGER NOT NULL
                    CHECK (max_daily_energy_wh > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (max_daily_energy_wh <= contracted_power_w * 24)
            )
            """,
            "CREATE INDEX des_energy_links_idx" " ON des_energy_links(plant_id, status)",
            """
            CREATE TABLE des_production (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES des_plants(id),
                train_id INTEGER REFERENCES des_trains(id),
                energy_link_id INTEGER REFERENCES des_energy_links(id),
                period_on TEXT NOT NULL,
                feed_milli_m3 INTEGER NOT NULL CHECK (feed_milli_m3 > 0),
                permeate_milli_m3 INTEGER NOT NULL
                    CHECK (permeate_milli_m3 > 0),
                brine_milli_m3 INTEGER NOT NULL
                    CHECK (brine_milli_m3 >= 0),
                energy_wh INTEGER NOT NULL CHECK (energy_wh >= 0),
                renewable_wh INTEGER NOT NULL CHECK (renewable_wh >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','locked')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (permeate_milli_m3 + brine_milli_m3
                    <= feed_milli_m3),
                CHECK (renewable_wh <= energy_wh),
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK ((status = 'draft') = (confirmed_by IS NULL)),
                CHECK (confirmed_on IS NULL OR confirmed_on >= period_on)
            )
            """,
            "CREATE INDEX des_production_idx" " ON des_production(plant_id, status, period_on)",
            "CREATE UNIQUE INDEX des_production_train_day_idx"
            " ON des_production(train_id, period_on)"
            " WHERE train_id IS NOT NULL",
            "CREATE UNIQUE INDEX des_production_plant_day_idx"
            " ON des_production(plant_id, period_on)"
            " WHERE train_id IS NULL",
            """
            CREATE TABLE des_quality (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES des_plants(id),
                point TEXT NOT NULL CHECK (point IN
                    ('feed','permeate','product','brine','distribution')),
                sampled_on TEXT NOT NULL,
                tds_mg_l INTEGER NOT NULL CHECK (tds_mg_l >= 0),
                ph_tenths INTEGER NOT NULL
                    CHECK (ph_tenths BETWEEN 0 AND 140),
                turbidity_milli_ntu INTEGER NOT NULL
                    CHECK (turbidity_milli_ntu >= 0),
                chlorine_milli_mg_l INTEGER NOT NULL
                    CHECK (chlorine_milli_mg_l >= 0),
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
                CHECK (verified_on IS NULL OR verified_on >= sampled_on)
            )
            """,
            "CREATE INDEX des_quality_idx" " ON des_quality(plant_id, status, sampled_on)",
            """
            CREATE TABLE des_offtakes (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES des_plants(id),
                buyer TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('municipal','industrial','agricultural','mining',
                     'utility')),
                contracted_m3_day INTEGER NOT NULL
                    CHECK (contracted_m3_day > 0),
                price_cents_per_m3 INTEGER NOT NULL
                    CHECK (price_cents_per_m3 >= 0),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','expired',
                     'terminated')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on)
            )
            """,
            "CREATE INDEX des_offtakes_idx ON des_offtakes(plant_id, status)",
            """
            CREATE TABLE des_deliveries (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                offtake_id INTEGER NOT NULL REFERENCES des_offtakes(id),
                delivered_on TEXT NOT NULL,
                volume_milli_m3 INTEGER NOT NULL
                    CHECK (volume_milli_m3 > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','void')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK ((status = 'confirmed')
                    = (confirmed_by IS NOT NULL)),
                CHECK (confirmed_on IS NULL
                    OR confirmed_on >= delivered_on)
            )
            """,
            "CREATE INDEX des_deliveries_idx"
            " ON des_deliveries(offtake_id, status, delivered_on)",
        ),
    ),
)
