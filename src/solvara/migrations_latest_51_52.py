"""Schema migrations (versions 51-52).

Round 96 split this >500-line module: version 51 stay
here, version 52 moved verbatim to smaller range modules,
and this module concatenates them in the original version
order under the existing name, so the registry schema.py
builds is byte-for-byte the same sequence of statements.
"""

from __future__ import annotations

from solvara.migrations_latest_51b import LATEST_51_B_STATEMENTS
from solvara.migrations_latest_52 import LATEST_52_MIGRATIONS

_LATEST_51_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        51,
        (
            """
            CREATE TABLE ccus_capture_units (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                technology TEXT NOT NULL CHECK (technology IN
                    ('amine','membrane','calcium_looping','oxy_fuel',
                     'direct_air','solid_sorbent')),
                capacity_grams_per_day INTEGER NOT NULL
                    CHECK (capacity_grams_per_day > 0),
                capture_target_bp INTEGER NOT NULL
                    CHECK (capture_target_bp BETWEEN 5000 AND 10000),
                min_load_bp INTEGER NOT NULL
                    CHECK (min_load_bp BETWEEN 0 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                commissioned_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX ccus_capture_units_idx" " ON ccus_capture_units(site_id, status)",
            """
            CREATE TABLE ccus_solvent_stocks (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                unit_id INTEGER NOT NULL REFERENCES ccus_capture_units(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('amine_solvent','solid_sorbent','activated_carbon',
                     'membrane_module','catalyst')),
                capacity_grams INTEGER NOT NULL CHECK (capacity_grams > 0),
                on_hand_grams INTEGER NOT NULL DEFAULT 0
                    CHECK (on_hand_grams >= 0),
                reorder_grams INTEGER NOT NULL CHECK (reorder_grams >= 0),
                cost_cents_per_tonne INTEGER NOT NULL
                    CHECK (cost_cents_per_tonne >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (on_hand_grams <= capacity_grams),
                CHECK (reorder_grams <= capacity_grams)
            )
            """,
            "CREATE INDEX ccus_solvent_stocks_idx" " ON ccus_solvent_stocks(unit_id, status)",
            """
            CREATE TABLE ccus_solvent_moves (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                stock_id INTEGER NOT NULL REFERENCES ccus_solvent_stocks(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('receipt','consume','reclaim','dispose')),
                quantity_grams INTEGER NOT NULL CHECK (quantity_grams > 0),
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
                CHECK ((status = 'confirmed') = (confirmed_by IS NOT NULL)),
                CHECK (confirmed_on IS NULL OR confirmed_on >= occurred_on)
            )
            """,
            "CREATE INDEX ccus_solvent_moves_idx"
            " ON ccus_solvent_moves(stock_id, status, occurred_on)",
            """
            CREATE TABLE ccus_capture_records (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                unit_id INTEGER NOT NULL REFERENCES ccus_capture_units(id),
                period_on TEXT NOT NULL,
                flue_grams INTEGER NOT NULL CHECK (flue_grams > 0),
                captured_grams INTEGER NOT NULL CHECK (captured_grams >= 0),
                energy_wh INTEGER NOT NULL CHECK (energy_wh >= 0),
                solvent_grams INTEGER NOT NULL CHECK (solvent_grams >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','locked')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (captured_grams <= flue_grams),
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK ((status = 'draft') = (confirmed_by IS NULL)),
                CHECK (confirmed_on IS NULL OR confirmed_on >= period_on)
            )
            """,
            "CREATE INDEX ccus_capture_records_idx"
            " ON ccus_capture_records(unit_id, status, period_on)",
            """
            CREATE TABLE ccus_storage_sites (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                geology TEXT NOT NULL CHECK (geology IN
                    ('saline_aquifer','depleted_gas','depleted_oil',
                     'basalt','coal_seam')),
                capacity_grams INTEGER NOT NULL CHECK (capacity_grams > 0),
                max_injection_grams_per_day INTEGER NOT NULL
                    CHECK (max_injection_grams_per_day > 0),
                max_pressure_milli_bar INTEGER NOT NULL
                    CHECK (max_pressure_milli_bar > 0),
                permit_expires_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                commissioned_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX ccus_storage_sites_idx" " ON ccus_storage_sites(site_id, status)",
            """
            CREATE TABLE ccus_injection_wells (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                storage_id INTEGER NOT NULL REFERENCES ccus_storage_sites(id),
                name TEXT NOT NULL,
                max_rate_grams_per_day INTEGER NOT NULL
                    CHECK (max_rate_grams_per_day > 0),
                max_pressure_milli_bar INTEGER NOT NULL
                    CHECK (max_pressure_milli_bar > 0),
                depth_milli_m INTEGER NOT NULL CHECK (depth_milli_m > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX ccus_injection_wells_idx" " ON ccus_injection_wells(storage_id, status)",
            """
            CREATE TABLE ccus_monitoring_wells (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                storage_id INTEGER NOT NULL REFERENCES ccus_storage_sites(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('pressure','groundwater','soil_gas','temperature')),
                depth_milli_m INTEGER NOT NULL CHECK (depth_milli_m > 0),
                sampling_interval_days INTEGER NOT NULL
                    CHECK (sampling_interval_days BETWEEN 1 AND 366),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX ccus_monitoring_wells_idx"
            " ON ccus_monitoring_wells(storage_id, status)",
            """
            CREATE TABLE ccus_monitoring_readings (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                well_id INTEGER NOT NULL REFERENCES ccus_monitoring_wells(id),
                read_on TEXT NOT NULL,
                pressure_milli_bar INTEGER NOT NULL
                    CHECK (pressure_milli_bar >= 0),
                co2_bp INTEGER NOT NULL CHECK (co2_bp BETWEEN 0 AND 10000),
                temperature_tenths_c INTEGER NOT NULL
                    CHECK (temperature_tenths_c BETWEEN -200 AND 2000),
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
                CHECK (verified_on IS NULL OR verified_on >= read_on)
            )
            """,
            *LATEST_51_B_STATEMENTS,
        ),
    ),
)

LATEST_51_52_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    _LATEST_51_MIGRATIONS + LATEST_52_MIGRATIONS
)
