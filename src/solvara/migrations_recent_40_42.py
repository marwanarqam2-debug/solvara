"""Schema migrations (versions 40-42).

Round 96 split this >500-line module: versions 40-41 stay
here, version 42 moved verbatim to smaller range modules,
and this module concatenates them in the original version
order under the existing name, so the registry schema.py
builds is byte-for-byte the same sequence of statements.
"""

from __future__ import annotations

from solvara.migrations_recent_41 import RECENT_41_MIGRATIONS
from solvara.migrations_recent_42 import RECENT_42_MIGRATIONS

_RECENT_40_41_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        40,
        (
            """
            CREATE TABLE geo_plants (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                plant_kind TEXT NOT NULL CHECK (plant_kind IN
                    ('flash','binary','dry_steam','enhanced')),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                rated_power_w INTEGER NOT NULL CHECK (rated_power_w > 0),
                thermal_capacity_w INTEGER NOT NULL
                    CHECK (thermal_capacity_w > 0),
                design_flow_milli_kg_s INTEGER NOT NULL
                    CHECK (design_flow_milli_kg_s > 0),
                reinjection_target_bp INTEGER NOT NULL
                    CHECK (reinjection_target_bp BETWEEN 1 AND 10000),
                min_pressure_milli_bar INTEGER NOT NULL
                    CHECK (min_pressure_milli_bar > 0),
                max_silica_milli_mg_l INTEGER NOT NULL
                    CHECK (max_silica_milli_mg_l > 0),
                scaling_limit_milli INTEGER NOT NULL
                    CHECK (scaling_limit_milli BETWEEN -5000 AND 5000),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX geo_plants_site_idx ON geo_plants(site_id, status)",
            """
            CREATE TABLE geo_wells (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES geo_plants(id),
                well_kind TEXT NOT NULL CHECK (well_kind IN
                    ('production','injection','monitoring')),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','drilling','completed','active','shut_in',
                     'workover','abandoned')),
                depth_milli_m INTEGER NOT NULL CHECK (depth_milli_m > 0),
                max_flow_milli_kg_s INTEGER NOT NULL
                    CHECK (max_flow_milli_kg_s >= 0),
                design_temp_milli_c INTEGER NOT NULL
                    CHECK (design_temp_milli_c BETWEEN 0 AND 400000),
                drilled_on TEXT,
                completed_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((well_kind = 'monitoring')
                    = (max_flow_milli_kg_s = 0)),
                CHECK (completed_on IS NULL OR drilled_on IS NOT NULL),
                CHECK (completed_on IS NULL OR completed_on >= drilled_on)
            )
            """,
            "CREATE INDEX geo_wells_plant_idx" " ON geo_wells(plant_id, status, well_kind)",
            """
            CREATE TABLE geo_reservoir_readings (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                well_id INTEGER NOT NULL REFERENCES geo_wells(id),
                read_at TEXT NOT NULL,
                pressure_milli_bar INTEGER NOT NULL
                    CHECK (pressure_milli_bar > 0),
                temp_milli_c INTEGER NOT NULL
                    CHECK (temp_milli_c BETWEEN 0 AND 400000),
                flow_milli_kg_s INTEGER NOT NULL
                    CHECK (flow_milli_kg_s >= 0),
                enthalpy_milli_kj_kg INTEGER NOT NULL
                    CHECK (enthalpy_milli_kj_kg > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_at TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status = 'verified') = (verified_by IS NOT NULL)),
                CHECK ((verified_by IS NULL) = (verified_at IS NULL))
            )
            """,
            "CREATE INDEX geo_readings_well_idx"
            " ON geo_reservoir_readings(well_id, status, read_at)",
            """
            CREATE TABLE geo_brine_samples (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                well_id INTEGER NOT NULL REFERENCES geo_wells(id),
                sampled_on TEXT NOT NULL,
                ph_milli INTEGER NOT NULL CHECK (ph_milli BETWEEN 0 AND 14000),
                silica_milli_mg_l INTEGER NOT NULL
                    CHECK (silica_milli_mg_l >= 0),
                chloride_milli_mg_l INTEGER NOT NULL
                    CHECK (chloride_milli_mg_l >= 0),
                tds_milli_mg_l INTEGER NOT NULL CHECK (tds_milli_mg_l >= 0),
                scaling_index_milli INTEGER NOT NULL
                    CHECK (scaling_index_milli BETWEEN -5000 AND 5000),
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
                CHECK (verified_on IS NULL OR verified_on >= sampled_on)
            )
            """,
            "CREATE INDEX geo_brine_well_idx" " ON geo_brine_samples(well_id, status, sampled_on)",
            """
            CREATE TABLE geo_reinjection_records (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES geo_plants(id),
                period_start TEXT NOT NULL,
                period_end TEXT NOT NULL,
                produced_kg INTEGER NOT NULL CHECK (produced_kg > 0),
                reinjected_kg INTEGER NOT NULL CHECK (reinjected_kg >= 0),
                vented_kg INTEGER NOT NULL CHECK (vented_kg >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','void')),
                waiver_reason TEXT NOT NULL DEFAULT '',
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (period_end > period_start),
                CHECK (reinjected_kg + vented_kg <= produced_kg),
                CHECK ((status = 'confirmed') = (confirmed_by IS NOT NULL)),
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK (confirmed_on IS NULL OR confirmed_on >= period_end)
            )
            """,
            "CREATE INDEX geo_reinjection_plant_idx"
            " ON geo_reinjection_records(plant_id, status, period_start)",
            """
            CREATE TABLE geo_workovers (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                well_id INTEGER NOT NULL REFERENCES geo_wells(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('scale_removal','pump_replacement','casing_repair',
                     'stimulation','inspection','other')),
                scheduled_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('planned','approved','in_progress','completed',
                     'cancelled')),
                cost_cents INTEGER NOT NULL CHECK (cost_cents >= 0),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_on TEXT,
                completed_by TEXT,
                completed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (status != 'planned' OR approved_by IS NULL),
                CHECK (status NOT IN ('approved','in_progress','completed')
                    OR approved_by IS NOT NULL),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK ((status = 'completed') = (completed_by IS NOT NULL)),
                CHECK ((completed_by IS NULL) = (completed_on IS NULL)),
                CHECK (completed_on IS NULL OR completed_on >= scheduled_on)
            )
            """,
            "CREATE INDEX geo_workovers_well_idx"
            " ON geo_workovers(well_id, status, scheduled_on)",
            """
            CREATE TABLE geo_output_records (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES geo_plants(id),
                period_start TEXT NOT NULL,
                period_end TEXT NOT NULL,
                electric_wh INTEGER NOT NULL CHECK (electric_wh >= 0),
                heat_wh INTEGER NOT NULL CHECK (heat_wh >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','void')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (period_end > period_start),
                CHECK (electric_wh + heat_wh > 0),
                CHECK ((status = 'confirmed') = (confirmed_by IS NOT NULL)),
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK (confirmed_on IS NULL OR confirmed_on >= period_end)
            )
            """,
            "CREATE INDEX geo_output_plant_idx"
            " ON geo_output_records(plant_id, status, period_start)",
            """
            CREATE TABLE geo_heat_sales (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES geo_plants(id),
                output_id INTEGER NOT NULL REFERENCES geo_output_records(id),
                buyer TEXT NOT NULL,
                heat_wh INTEGER NOT NULL CHECK (heat_wh > 0),
                price_micro_cents_per_kwh INTEGER NOT NULL
                    CHECK (price_micro_cents_per_kwh >= 0),
                amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','settled','void')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                settled_by TEXT,
                settled_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (status != 'draft' OR confirmed_by IS NULL),
                CHECK (status NOT IN ('confirmed','settled')
                    OR confirmed_by IS NOT NULL),
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK ((status = 'settled') = (settled_by IS NOT NULL)),
                CHECK ((settled_by IS NULL) = (settled_on IS NULL)),
                CHECK (settled_on IS NULL OR settled_on >= confirmed_on)
            )
            """,
            "CREATE INDEX geo_heat_sales_plant_idx"
            " ON geo_heat_sales(plant_id, status, output_id)",
        ),
    ),
)

RECENT_40_42_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    _RECENT_40_41_MIGRATIONS + RECENT_41_MIGRATIONS + RECENT_42_MIGRATIONS
)
