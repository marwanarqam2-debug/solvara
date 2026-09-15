"""Schema migrations (versions 41-41).

Split verbatim from ``migrations_recent_40_42`` so each module stays
small; the aggregator concatenates in version order and
the registry sequence is unchanged.
"""

from __future__ import annotations

RECENT_41_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        41,
        (
            """
            CREATE TABLE soiling_stations (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                asset_id INTEGER REFERENCES assets(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('reference_cell','paired_module','dust_sensor',
                     'optical')),
                tilt_tenths_deg INTEGER NOT NULL
                    CHECK (tilt_tenths_deg BETWEEN 0 AND 900),
                trigger_loss_bp INTEGER NOT NULL
                    CHECK (trigger_loss_bp BETWEEN 1 AND 10000),
                reference_capacity_w INTEGER NOT NULL
                    CHECK (reference_capacity_w > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX soiling_stations_site_idx" " ON soiling_stations(site_id, status, kind)",
            """
            CREATE TABLE soiling_measurements (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                station_id INTEGER NOT NULL
                    REFERENCES soiling_stations(id),
                recorded_on TEXT NOT NULL,
                clean_yield_wh INTEGER NOT NULL
                    CHECK (clean_yield_wh > 0),
                soiled_yield_wh INTEGER NOT NULL
                    CHECK (soiled_yield_wh >= 0),
                dust_density_milli_g_m2 INTEGER NOT NULL
                    CHECK (dust_density_milli_g_m2 >= 0),
                rainfall_milli_mm INTEGER NOT NULL
                    CHECK (rainfall_milli_mm >= 0),
                method TEXT NOT NULL CHECK (method IN
                    ('paired_reference','iv_curve','optical','manual')),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (soiled_yield_wh <= clean_yield_wh),
                CHECK ((status = 'verified')
                    = (verified_by IS NOT NULL)),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK (verified_on IS NULL
                    OR verified_on >= recorded_on)
            )
            """,
            "CREATE INDEX soiling_measurements_station_idx"
            " ON soiling_measurements(station_id, status, recorded_on)",
            """
            CREATE TABLE cleaning_robots (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('dry_brush','wet_wash','hybrid','tractor_mounted')),
                coverage_milli_ha_day INTEGER NOT NULL
                    CHECK (coverage_milli_ha_day > 0),
                water_tank_milli_l INTEGER NOT NULL
                    CHECK (water_tank_milli_l >= 0),
                energy_per_ha_wh INTEGER NOT NULL
                    CHECK (energy_per_ha_wh >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (kind != 'dry_brush' OR water_tank_milli_l = 0),
                CHECK (kind NOT IN ('wet_wash','hybrid')
                    OR water_tank_milli_l > 0)
            )
            """,
            "CREATE INDEX cleaning_robots_site_idx" " ON cleaning_robots(site_id, status, kind)",
            """
            CREATE TABLE cleaning_campaigns (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                robot_id INTEGER REFERENCES cleaning_robots(id),
                asset_id INTEGER REFERENCES assets(id),
                station_id INTEGER REFERENCES soiling_stations(id),
                method TEXT NOT NULL CHECK (method IN
                    ('robot_dry','robot_wet','manual_wet','manual_dry',
                     'tractor')),
                planned_area_milli_ha INTEGER NOT NULL
                    CHECK (planned_area_milli_ha > 0),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                energy_price_micro_cents_per_kwh INTEGER NOT NULL
                    CHECK (energy_price_micro_cents_per_kwh >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','approved','in_progress','completed',
                     'settled','cancelled')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                completed_by TEXT,
                completed_on TEXT,
                cleaned_area_milli_ha INTEGER
                    CHECK (cleaned_area_milli_ha > 0),
                water_used_milli_l INTEGER
                    CHECK (water_used_milli_l >= 0),
                cost_cents INTEGER CHECK (cost_cents >= 0),
                recovered_energy_wh INTEGER
                    CHECK (recovered_energy_wh >= 0),
                settled_by TEXT,
                settled_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on),
                CHECK (method NOT IN ('robot_dry','robot_wet','tractor')
                    OR robot_id IS NOT NULL),
                CHECK (method NOT IN ('manual_wet','manual_dry')
                    OR robot_id IS NULL),
                CHECK (status = 'draft' OR status = 'cancelled'
                    OR approved_by IS NOT NULL),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (status NOT IN ('completed','settled')
                    OR completed_by IS NOT NULL),
                CHECK ((completed_by IS NULL)
                    = (completed_on IS NULL)),
                CHECK ((status IN ('completed','settled'))
                    = (cleaned_area_milli_ha IS NOT NULL)),
                CHECK ((cleaned_area_milli_ha IS NULL)
                    = (water_used_milli_l IS NULL)),
                CHECK ((cleaned_area_milli_ha IS NULL)
                    = (cost_cents IS NULL)),
                CHECK ((cleaned_area_milli_ha IS NULL)
                    = (recovered_energy_wh IS NULL)),
                CHECK (cleaned_area_milli_ha IS NULL
                    OR cleaned_area_milli_ha
                        <= planned_area_milli_ha),
                CHECK (method NOT IN ('robot_dry','manual_dry')
                    OR water_used_milli_l IS NULL
                    OR water_used_milli_l = 0),
                CHECK ((status = 'settled')
                    = (settled_by IS NOT NULL)),
                CHECK ((settled_by IS NULL) = (settled_on IS NULL)),
                CHECK (completed_on IS NULL
                    OR completed_on >= starts_on),
                CHECK (settled_on IS NULL
                    OR settled_on >= completed_on)
            )
            """,
            "CREATE INDEX cleaning_campaigns_site_idx"
            " ON cleaning_campaigns(site_id, status, starts_on)",
            "CREATE INDEX cleaning_campaigns_robot_idx"
            " ON cleaning_campaigns(robot_id, status, starts_on)",
            """
            CREATE TABLE tracker_fleets (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                asset_id INTEGER REFERENCES assets(id),
                axis_kind TEXT NOT NULL CHECK (axis_kind IN
                    ('single_axis','dual_axis')),
                tracker_count INTEGER NOT NULL
                    CHECK (tracker_count > 0),
                rated_power_w INTEGER NOT NULL
                    CHECK (rated_power_w > 0),
                stow_wind_tenths_ms INTEGER NOT NULL
                    CHECK (stow_wind_tenths_ms > 0),
                stow_angle_tenths_deg INTEGER NOT NULL
                    CHECK (stow_angle_tenths_deg BETWEEN -900 AND 900),
                min_angle_tenths_deg INTEGER NOT NULL
                    CHECK (min_angle_tenths_deg BETWEEN -900 AND 900),
                max_angle_tenths_deg INTEGER NOT NULL
                    CHECK (max_angle_tenths_deg BETWEEN -900 AND 900),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (min_angle_tenths_deg < max_angle_tenths_deg),
                CHECK (stow_angle_tenths_deg
                    BETWEEN min_angle_tenths_deg
                    AND max_angle_tenths_deg)
            )
            """,
            "CREATE INDEX tracker_fleets_site_idx" " ON tracker_fleets(site_id, status, axis_kind)",
            """
            CREATE TABLE tracker_stow_events (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                fleet_id INTEGER NOT NULL REFERENCES tracker_fleets(id),
                reason TEXT NOT NULL CHECK (reason IN
                    ('wind','hail','snow','maintenance','grid')),
                starts_at TEXT NOT NULL,
                ends_at TEXT,
                peak_wind_tenths_ms INTEGER NOT NULL
                    CHECK (peak_wind_tenths_ms >= 0),
                angle_tenths_deg INTEGER NOT NULL
                    CHECK (angle_tenths_deg BETWEEN -900 AND 900),
                status TEXT NOT NULL CHECK (status IN
                    ('active','completed','cancelled')),
                created_by TEXT NOT NULL,
                completed_by TEXT,
                lost_energy_wh INTEGER CHECK (lost_energy_wh >= 0),
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_at IS NULL OR ends_at > starts_at),
                CHECK ((status = 'completed') = (ends_at IS NOT NULL)),
                CHECK ((status = 'completed')
                    = (completed_by IS NOT NULL)),
                CHECK ((status = 'completed')
                    = (lost_energy_wh IS NOT NULL))
            )
            """,
            "CREATE INDEX tracker_stow_events_fleet_idx"
            " ON tracker_stow_events(fleet_id, status, starts_at)",
        ),
    ),
)
