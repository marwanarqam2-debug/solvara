"""Schema migrations (versions 43-45).

Round 96 split this >500-line module: version 43 stay
here, version 44, version 45 moved verbatim to smaller range modules,
and this module concatenates them in the original version
order under the existing name, so the registry schema.py
builds is byte-for-byte the same sequence of statements.
"""

from __future__ import annotations

from solvara.migrations_recent_44 import RECENT_44_MIGRATIONS
from solvara.migrations_recent_45 import RECENT_45_MIGRATIONS

_RECENT_43_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        43,
        (
            """
            CREATE TABLE csp_plants (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                technology TEXT NOT NULL CHECK (technology IN
                    ('tower','trough','fresnel','dish')),
                rated_power_w INTEGER NOT NULL CHECK (rated_power_w > 0),
                thermal_capacity_w INTEGER NOT NULL
                    CHECK (thermal_capacity_w > 0),
                aperture_area_milli_m2 INTEGER NOT NULL
                    CHECK (aperture_area_milli_m2 > 0),
                design_dni_w_m2 INTEGER NOT NULL
                    CHECK (design_dni_w_m2 BETWEEN 1 AND 1500),
                cold_temp_tenths_c INTEGER NOT NULL
                    CHECK (cold_temp_tenths_c BETWEEN -500 AND 12000),
                hot_temp_tenths_c INTEGER NOT NULL
                    CHECK (hot_temp_tenths_c BETWEEN -500 AND 12000),
                min_load_bp INTEGER NOT NULL
                    CHECK (min_load_bp BETWEEN 1 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','commissioning','operating',
                     'maintenance','decommissioned')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (thermal_capacity_w > rated_power_w),
                CHECK (hot_temp_tenths_c > cold_temp_tenths_c)
            )
            """,
            "CREATE INDEX csp_plants_site_idx" " ON csp_plants(site_id, status, technology)",
            """
            CREATE TABLE heliostat_fields (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES csp_plants(id),
                mirror_count INTEGER NOT NULL CHECK (mirror_count > 0),
                mirror_area_milli_m2 INTEGER NOT NULL
                    CHECK (mirror_area_milli_m2 > 0),
                reflectivity_target_bp INTEGER NOT NULL
                    CHECK (reflectivity_target_bp BETWEEN 1 AND 10000),
                wash_interval_days INTEGER NOT NULL
                    CHECK (wash_interval_days > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX heliostat_fields_plant_idx" " ON heliostat_fields(plant_id, status)",
            """
            CREATE TABLE csp_receivers (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES csp_plants(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('external','tubular','volumetric')),
                rated_thermal_w INTEGER NOT NULL
                    CHECK (rated_thermal_w > 0),
                max_temp_tenths_c INTEGER NOT NULL
                    CHECK (max_temp_tenths_c BETWEEN 0 AND 12000),
                efficiency_bp INTEGER NOT NULL
                    CHECK (efficiency_bp BETWEEN 1 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX csp_receivers_plant_idx" " ON csp_receivers(plant_id, status, kind)",
            """
            CREATE TABLE thermal_storage_units (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES csp_plants(id),
                medium TEXT NOT NULL CHECK (medium IN
                    ('molten_salt','thermal_oil','concrete',
                     'phase_change','steam_accumulator')),
                capacity_thermal_wh INTEGER NOT NULL
                    CHECK (capacity_thermal_wh > 0),
                stored_thermal_wh INTEGER NOT NULL DEFAULT 0
                    CHECK (stored_thermal_wh >= 0),
                charge_rate_w INTEGER NOT NULL CHECK (charge_rate_w > 0),
                discharge_rate_w INTEGER NOT NULL
                    CHECK (discharge_rate_w > 0),
                hot_tank_capacity_kg INTEGER NOT NULL
                    CHECK (hot_tank_capacity_kg >= 0),
                cold_tank_capacity_kg INTEGER NOT NULL
                    CHECK (cold_tank_capacity_kg >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (stored_thermal_wh <= capacity_thermal_wh),
                CHECK (medium != 'molten_salt'
                    OR (hot_tank_capacity_kg > 0
                        AND cold_tank_capacity_kg > 0))
            )
            """,
            "CREATE INDEX thermal_storage_units_plant_idx"
            " ON thermal_storage_units(plant_id, status, medium)",
            """
            CREATE TABLE csp_fluid_stocks (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES csp_plants(id),
                fluid_kind TEXT NOT NULL CHECK (fluid_kind IN
                    ('nitrate_salt','synthetic_oil','silicone_oil',
                     'steam_water')),
                capacity_kg INTEGER NOT NULL CHECK (capacity_kg > 0),
                inventory_kg INTEGER NOT NULL DEFAULT 0
                    CHECK (inventory_kg >= 0),
                min_level_kg INTEGER NOT NULL CHECK (min_level_kg >= 0),
                unit_cost_cents_per_kg INTEGER NOT NULL
                    CHECK (unit_cost_cents_per_kg >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (inventory_kg <= capacity_kg),
                CHECK (min_level_kg <= capacity_kg)
            )
            """,
            "CREATE INDEX csp_fluid_stocks_plant_idx"
            " ON csp_fluid_stocks(plant_id, status, fluid_kind)",
            """
            CREATE TABLE csp_fluid_movements (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                stock_id INTEGER NOT NULL REFERENCES csp_fluid_stocks(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('receipt','issue','return','loss')),
                quantity_kg INTEGER NOT NULL CHECK (quantity_kg > 0),
                occurred_on TEXT NOT NULL,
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
                CHECK (verified_on IS NULL OR verified_on >= occurred_on)
            )
            """,
            "CREATE INDEX csp_fluid_movements_stock_idx"
            " ON csp_fluid_movements(stock_id, status, occurred_on)",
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
        ),
    ),
)

RECENT_43_45_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    _RECENT_43_MIGRATIONS + RECENT_44_MIGRATIONS + RECENT_45_MIGRATIONS
)
