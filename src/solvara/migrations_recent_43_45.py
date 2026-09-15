"""Schema migrations (versions 43-45).

Round 96 split this >500-line module: version 43 stay
here, version 44, version 45 moved verbatim to smaller range modules,
and this module concatenates them in the original version
order under the existing name, so the registry schema.py
builds is byte-for-byte the same sequence of statements.
"""

from __future__ import annotations

from solvara.migrations_recent_43b import RECENT_43_B_STATEMENTS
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
            *RECENT_43_B_STATEMENTS,
        ),
    ),
)

RECENT_43_45_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    _RECENT_43_MIGRATIONS + RECENT_44_MIGRATIONS + RECENT_45_MIGRATIONS
)
