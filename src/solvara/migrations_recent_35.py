"""Schema migrations (version 35), split from ``migrations_recent_34_36``.

Append-only and verbatim: round 96 moved these versions out of
the >500-line ``migrations_recent_34_36`` module without editing a statement;
``migrations_recent_34_36`` concatenates them back in version order.
"""

from __future__ import annotations

from solvara.migrations_recent_35b import RECENT_35_B_STATEMENTS

_RECENT_35_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        35,
        (
            """
            CREATE TABLE blackstart_units (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                asset_id INTEGER NOT NULL UNIQUE REFERENCES assets(id),
                source_kind TEXT NOT NULL CHECK (source_kind IN
                    ('battery','grid_forming_inverter','diesel_genset',
                     'gas_turbine','hydro_turbine','other')),
                cranking_power_w INTEGER NOT NULL
                    CHECK (cranking_power_w > 0),
                cranking_energy_wh INTEGER NOT NULL
                    CHECK (cranking_energy_wh > 0),
                start_time_seconds INTEGER NOT NULL
                    CHECK (start_time_seconds BETWEEN 1 AND 3600),
                fuel_kind TEXT NOT NULL CHECK (fuel_kind IN
                    ('none','diesel','gas','hydrogen','battery_charge')),
                min_reserve_bp INTEGER NOT NULL
                    CHECK (min_reserve_bp BETWEEN 0 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('registered','available','unavailable',
                     'maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (source_kind != 'battery'
                    OR fuel_kind = 'battery_charge'),
                CHECK (source_kind != 'diesel_genset'
                    OR fuel_kind = 'diesel')
            )
            """,
            "CREATE INDEX blackstart_units_site_idx"
            " ON blackstart_units(site_id, status, source_kind)",
            """
            CREATE TABLE cranking_paths (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                unit_id INTEGER NOT NULL REFERENCES blackstart_units(id),
                target_asset_id INTEGER REFERENCES assets(id),
                path_kind TEXT NOT NULL CHECK (path_kind IN
                    ('aux_supply','station_service','feeder_energisation',
                     'transformer_energisation','other')),
                voltage_kv_milli INTEGER NOT NULL
                    CHECK (voltage_kv_milli > 0),
                max_load_w INTEGER NOT NULL CHECK (max_load_w > 0),
                losses_bp INTEGER NOT NULL
                    CHECK (losses_bp BETWEEN 0 AND 9999),
                switching_steps INTEGER NOT NULL
                    CHECK (switching_steps BETWEEN 1 AND 100),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','approved','suspended','retired')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (status != 'draft' OR approved_by IS NULL),
                CHECK (status NOT IN ('approved','suspended')
                    OR approved_by IS NOT NULL),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL))
            )
            """,
            "CREATE INDEX cranking_paths_unit_idx" " ON cranking_paths(unit_id, status, path_kind)",
            """
            CREATE TABLE island_zones (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                zone_kind TEXT NOT NULL CHECK (zone_kind IN
                    ('microgrid','campus','industrial','community','other')),
                nominal_voltage_kv_milli INTEGER NOT NULL
                    CHECK (nominal_voltage_kv_milli > 0),
                frequency_milli_hz INTEGER NOT NULL
                    CHECK (frequency_milli_hz BETWEEN 45000 AND 65000),
                max_island_load_w INTEGER NOT NULL
                    CHECK (max_island_load_w > 0),
                min_generation_w INTEGER NOT NULL
                    CHECK (min_generation_w >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','islandable','islanded',
                     'grid_connected','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (min_generation_w <= max_island_load_w)
            )
            """,
            "CREATE INDEX island_zones_site_idx" " ON island_zones(site_id, status, zone_kind)",
            """
            CREATE TABLE critical_loads (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                zone_id INTEGER NOT NULL REFERENCES island_zones(id),
                tier INTEGER NOT NULL CHECK (tier BETWEEN 1 AND 3),
                load_name TEXT NOT NULL,
                demand_w INTEGER NOT NULL CHECK (demand_w > 0),
                shed_priority INTEGER NOT NULL
                    CHECK (shed_priority BETWEEN 1 AND 999),
                status TEXT NOT NULL CHECK (status IN
                    ('active','suspended','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (zone_id, shed_priority),
                CHECK (tier != 1 OR status != 'suspended')
            )
            """,
            "CREATE INDEX critical_loads_zone_idx" " ON critical_loads(zone_id, tier, status)",
            """
            CREATE TABLE restoration_sequences (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                zone_id INTEGER REFERENCES island_zones(id),
                name TEXT NOT NULL,
                trigger_kind TEXT NOT NULL CHECK (trigger_kind IN
                    ('total_blackout','partial_blackout','islanding',
                     'planned_test','other')),
                target_duration_minutes INTEGER NOT NULL
                    CHECK (target_duration_minutes BETWEEN 1 AND 10080),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','approved','active','completed',
                     'aborted','superseded')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                started_at TEXT,
                completed_at TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (status != 'draft' OR approved_by IS NULL),
                CHECK (status NOT IN ('approved','active','completed','aborted')
                    OR approved_by IS NOT NULL),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (status NOT IN ('active','completed','aborted')
                    OR started_at IS NOT NULL),
                CHECK ((status IN ('completed','aborted'))
                    = (completed_at IS NOT NULL)),
                CHECK (completed_at IS NULL OR completed_at > started_at)
            )
            """,
            "CREATE INDEX restoration_sequences_site_idx"
            " ON restoration_sequences(site_id, status, trigger_kind)",
            """
            CREATE TABLE restoration_steps (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                sequence_id INTEGER NOT NULL
                    REFERENCES restoration_sequences(id),
                step_order INTEGER NOT NULL
                    CHECK (step_order BETWEEN 1 AND 999),
                action_kind TEXT NOT NULL CHECK (action_kind IN
                    ('start_unit','energise_feeder','pickup_load',
                     'synchronise','switching','verify','other')),
                unit_id INTEGER REFERENCES blackstart_units(id),
                zone_id INTEGER REFERENCES island_zones(id),
                load_tier INTEGER CHECK (load_tier BETWEEN 1 AND 3),
                estimated_minutes INTEGER NOT NULL
                    CHECK (estimated_minutes BETWEEN 1 AND 1440),
                depends_on_order INTEGER
                    CHECK (depends_on_order >= 1),
                status TEXT NOT NULL CHECK (status IN
                    ('pending','in_progress','done','skipped','failed')),
                created_by TEXT NOT NULL,
                completed_by TEXT,
                completed_at TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (sequence_id, step_order),
                CHECK (depends_on_order IS NULL
                    OR depends_on_order < step_order),
                CHECK (action_kind != 'start_unit'
                    OR unit_id IS NOT NULL),
                CHECK (action_kind != 'pickup_load'
                    OR load_tier IS NOT NULL),
                CHECK ((status IN ('done','skipped','failed'))
                    = (completed_by IS NOT NULL)),
                CHECK ((completed_by IS NULL)
                    = (completed_at IS NULL))
            )
            """,
            *RECENT_35_B_STATEMENTS,
        ),
    ),
)

RECENT_35_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = _RECENT_35_MIGRATIONS
