"""Schema migrations (versions 68-69): long-duration thermal storage.

68 registers the thermal stores themselves and their multi-day
charge/discharge dispatches; 69 adds verified inventory readings
(state of charge in heat, not electrons) and the seasonal campaigns
that steer a store across a summer charge or a winter discharge.
This is dispatch operations for heat held for days to months --
distinct from LDES contracts, which sell long-duration electrical
capacity, and from CSP thermal storage, which buffers one solar
field's steam cycle.
"""

from __future__ import annotations

LATEST_68_69_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        68,
        (
            """
            CREATE TABLE ldts_stores (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                medium TEXT NOT NULL CHECK (medium IN
                    ('molten_salt','crushed_rock','sand','ceramic',
                     'concrete','phase_change','hot_water_pit')),
                capacity_wh INTEGER NOT NULL CHECK (capacity_wh > 0),
                charge_power_w INTEGER NOT NULL CHECK (charge_power_w > 0),
                discharge_power_w INTEGER NOT NULL
                    CHECK (discharge_power_w > 0),
                min_temp_tenths INTEGER NOT NULL
                    CHECK (min_temp_tenths BETWEEN -500 AND 12000),
                max_temp_tenths INTEGER NOT NULL
                    CHECK (max_temp_tenths BETWEEN -500 AND 12000),
                standing_loss_bp_per_day INTEGER NOT NULL
                    CHECK (standing_loss_bp_per_day BETWEEN 0 AND 1000),
                reserve_floor_bp INTEGER NOT NULL
                    CHECK (reserve_floor_bp BETWEEN 0 AND 9000),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','maintenance','retired')),
                commissioned_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (max_temp_tenths > min_temp_tenths),
                CHECK (capacity_wh >= discharge_power_w * 24)
            )
            """,
            "CREATE INDEX ldts_stores_idx ON ldts_stores(site_id, status)",
            """
            CREATE TABLE ldts_dispatches (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                store_id INTEGER NOT NULL REFERENCES ldts_stores(id),
                direction TEXT NOT NULL CHECK (direction IN
                    ('charge','discharge')),
                source_sink TEXT NOT NULL CHECK (source_sink IN
                    ('solar_surplus','grid_import','waste_heat','heat_pump',
                     'district_heat','power_block','industrial_heat',
                     'process_steam')),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                power_w INTEGER NOT NULL CHECK (power_w > 0),
                energy_wh INTEGER NOT NULL CHECK (energy_wh > 0),
                start_temp_tenths INTEGER NOT NULL,
                end_temp_tenths INTEGER NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('planned','confirmed','completed','cancelled')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on),
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK (status NOT IN ('confirmed','completed')
                       OR confirmed_by IS NOT NULL),
                CHECK (status <> 'planned' OR confirmed_by IS NULL),
                CHECK (confirmed_on IS NULL OR confirmed_on >= starts_on),
                CHECK ((direction = 'charge'
                        AND end_temp_tenths >= start_temp_tenths)
                       OR (direction = 'discharge'
                           AND end_temp_tenths <= start_temp_tenths))
            )
            """,
            "CREATE INDEX ldts_dispatches_idx"
            " ON ldts_dispatches(store_id, status, starts_on)",
        ),
    ),
    (
        69,
        (
            """
            CREATE TABLE ldts_readings (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                store_id INTEGER NOT NULL REFERENCES ldts_stores(id),
                recorded_on TEXT NOT NULL,
                stored_wh INTEGER NOT NULL CHECK (stored_wh >= 0),
                mean_temp_tenths INTEGER NOT NULL,
                stratification_bp INTEGER NOT NULL
                    CHECK (stratification_bp BETWEEN 0 AND 10000),
                standing_loss_wh INTEGER NOT NULL
                    CHECK (standing_loss_wh >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified')
                       = (verified_by IS NOT NULL)),
                CHECK (verified_on IS NULL
                       OR verified_on >= recorded_on)
            )
            """,
            "CREATE INDEX ldts_readings_idx"
            " ON ldts_readings(store_id, status, recorded_on)",
            """
            CREATE TABLE ldts_campaigns (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                store_id INTEGER NOT NULL REFERENCES ldts_stores(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('summer_charge','winter_discharge','shoulder_hold',
                     'peak_shave','maintenance_drawdown')),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                target_stored_wh INTEGER NOT NULL
                    CHECK (target_stored_wh >= 0),
                reserve_floor_wh INTEGER NOT NULL
                    CHECK (reserve_floor_wh >= 0),
                max_dispatch_power_w INTEGER NOT NULL
                    CHECK (max_dispatch_power_w > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','completed','cancelled')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on),
                CHECK (reserve_floor_wh < target_stored_wh
                       OR kind IN ('winter_discharge',
                                   'maintenance_drawdown')),
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK (status NOT IN ('active','completed')
                       OR confirmed_by IS NOT NULL),
                CHECK (status <> 'draft' OR confirmed_by IS NULL),
                CHECK (confirmed_on IS NULL OR confirmed_on >= starts_on)
            )
            """,
            "CREATE INDEX ldts_campaigns_idx"
            " ON ldts_campaigns(store_id, status, starts_on)",
        ),
    ),
)
