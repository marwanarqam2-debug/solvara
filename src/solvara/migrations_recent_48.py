"""Schema migrations (version 48), split from ``migrations_recent_46_48``.

Append-only and verbatim: round 96 moved these versions out of
the >500-line ``migrations_recent_46_48`` module without editing a statement;
``migrations_recent_46_48`` concatenates them back in version order.
"""

from __future__ import annotations

RECENT_48_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        48,
        (
            """
            CREATE TABLE ef_plants (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                product TEXT NOT NULL CHECK (product IN
                    ('green_ammonia','e_methanol','e_methane','e_kerosene')),
                route TEXT NOT NULL CHECK (route IN
                    ('haber_bosch','methanol_synthesis','methanation',
                     'fischer_tropsch')),
                capacity_tonnes_per_day INTEGER NOT NULL
                    CHECK (capacity_tonnes_per_day > 0),
                design_specific_energy_kwh_per_tonne INTEGER NOT NULL
                    CHECK (design_specific_energy_kwh_per_tonne > 0),
                carbon_limit_tenths_g_per_mj INTEGER NOT NULL
                    CHECK (carbon_limit_tenths_g_per_mj > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                opened_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (status = 'draft' OR opened_on IS NOT NULL
                    OR status = 'retired')
            )
            """,
            "CREATE INDEX ef_plants_site_idx ON ef_plants(site_id, status)",
            """
            CREATE TABLE ef_loops (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES ef_plants(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('synthesis','air_separation','refrigeration',
                     'compression','purification','cracking')),
                sequence INTEGER NOT NULL CHECK (sequence > 0),
                capacity_tonnes_per_day INTEGER NOT NULL
                    CHECK (capacity_tonnes_per_day > 0),
                design_pressure_tenths_bar INTEGER NOT NULL
                    CHECK (design_pressure_tenths_bar > 0),
                design_temp_c INTEGER NOT NULL
                    CHECK (design_temp_c BETWEEN -100 AND 600),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE UNIQUE INDEX ef_loops_sequence_idx"
            " ON ef_loops(plant_id, sequence) WHERE status != 'retired'",
            "CREATE INDEX ef_loops_plant_idx ON ef_loops(plant_id, status)",
            """
            CREATE TABLE ef_catalysts (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                loop_id INTEGER NOT NULL REFERENCES ef_loops(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('iron','ruthenium','copper_zinc','nickel','cobalt',
                     'zeolite')),
                supplier TEXT NOT NULL,
                installed_on TEXT NOT NULL,
                design_life_days INTEGER NOT NULL
                    CHECK (design_life_days > 0),
                initial_activity_bp INTEGER NOT NULL
                    CHECK (initial_activity_bp BETWEEN 1 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('installed','active','degraded','spent','removed')),
                activated_by TEXT,
                activated_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((activated_by IS NULL) = (activated_on IS NULL)),
                CHECK (status = 'installed' OR activated_by IS NOT NULL
                    OR status = 'removed'),
                CHECK (activated_on IS NULL OR activated_on >= installed_on)
            )
            """,
            "CREATE UNIQUE INDEX ef_catalysts_active_idx"
            " ON ef_catalysts(loop_id) WHERE status = 'active'",
            "CREATE INDEX ef_catalysts_loop_idx ON ef_catalysts(loop_id, status)",
            """
            CREATE TABLE ef_tanks (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES ef_plants(id),
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('refrigerated','pressurised','cryogenic','ambient')),
                capacity_tonnes INTEGER NOT NULL
                    CHECK (capacity_tonnes > 0),
                heel_tonnes INTEGER NOT NULL CHECK (heel_tonnes >= 0),
                inventory_tonnes INTEGER NOT NULL DEFAULT 0
                    CHECK (inventory_tonnes >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (heel_tonnes < capacity_tonnes),
                CHECK (inventory_tonnes <= capacity_tonnes)
            )
            """,
            "CREATE INDEX ef_tanks_plant_idx ON ef_tanks(plant_id, status)",
            """
            CREATE TABLE ef_tank_moves (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                tank_id INTEGER NOT NULL REFERENCES ef_tanks(id),
                kind TEXT NOT NULL CHECK (kind IN ('fill','draw')),
                quantity_tonnes INTEGER NOT NULL
                    CHECK (quantity_tonnes > 0),
                occurred_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                verified_by TEXT,
                verified_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified') = (verified_by IS NOT NULL)),
                CHECK (verified_on IS NULL OR verified_on >= occurred_on)
            )
            """,
            "CREATE INDEX ef_tank_moves_tank_idx" " ON ef_tank_moves(tank_id, status, occurred_on)",
            """
            CREATE TABLE ef_terminals (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                mode TEXT NOT NULL CHECK (mode IN
                    ('marine','rail','road','pipeline')),
                berths INTEGER NOT NULL CHECK (berths > 0),
                max_loading_tonnes_per_day INTEGER NOT NULL
                    CHECK (max_loading_tonnes_per_day > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','retired')),
                opened_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (status = 'draft' OR opened_on IS NOT NULL
                    OR status = 'retired')
            )
            """,
            "CREATE INDEX ef_terminals_site_idx" " ON ef_terminals(site_id, status)",
            """
            CREATE TABLE ef_contracts (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES ef_plants(id),
                buyer TEXT NOT NULL,
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                total_tonnes INTEGER NOT NULL CHECK (total_tonnes > 0),
                price_cents_per_tonne INTEGER NOT NULL
                    CHECK (price_cents_per_tonne >= 0),
                take_or_pay_bp INTEGER NOT NULL
                    CHECK (take_or_pay_bp BETWEEN 0 AND 10000),
                max_carbon_tenths_g_per_mj INTEGER NOT NULL
                    CHECK (max_carbon_tenths_g_per_mj > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','expired','terminated')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on)
            )
            """,
            "CREATE INDEX ef_contracts_plant_idx" " ON ef_contracts(plant_id, status, starts_on)",
            """
            CREATE TABLE ef_shipments (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                contract_id INTEGER NOT NULL REFERENCES ef_contracts(id),
                terminal_id INTEGER NOT NULL REFERENCES ef_terminals(id),
                tank_id INTEGER NOT NULL REFERENCES ef_tanks(id),
                quantity_tonnes INTEGER NOT NULL
                    CHECK (quantity_tonnes > 0),
                carrier TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('planned','loading','loaded','in_transit','delivered',
                     'rejected','cancelled')),
                loaded_on TEXT,
                delivered_on TEXT,
                carbon_tenths_g_per_mj INTEGER
                    CHECK (carbon_tenths_g_per_mj IS NULL
                        OR carbon_tenths_g_per_mj > 0),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((status IN ('planned','loading','cancelled'))
                    = (loaded_on IS NULL)),
                CHECK ((status IN ('delivered','rejected'))
                    = (delivered_on IS NOT NULL)),
                CHECK (delivered_on IS NULL OR delivered_on >= loaded_on),
                CHECK (loaded_on IS NULL
                    OR carbon_tenths_g_per_mj IS NOT NULL)
            )
            """,
            "CREATE INDEX ef_shipments_contract_idx" " ON ef_shipments(contract_id, status)",
            "CREATE INDEX ef_shipments_terminal_idx" " ON ef_shipments(terminal_id, status)",
            "CREATE INDEX ef_shipments_tank_idx" " ON ef_shipments(tank_id, status)",
            """
            CREATE TABLE ef_safety_cases (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES ef_plants(id),
                title TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('process_safety','marine_loading','storage',
                     'transport','environmental')),
                issued_on TEXT NOT NULL,
                expires_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','expired','withdrawn')),
                approved_by TEXT,
                approved_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (expires_on > issued_on),
                CHECK ((approved_by IS NULL) = (approved_on IS NULL)),
                CHECK (status = 'draft' OR approved_by IS NOT NULL
                    OR status = 'withdrawn'),
                CHECK (approved_on IS NULL OR approved_on >= issued_on)
            )
            """,
            "CREATE INDEX ef_safety_cases_plant_idx"
            " ON ef_safety_cases(plant_id, status, expires_on)",
            """
            CREATE TABLE ef_intensity_records (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                plant_id INTEGER NOT NULL REFERENCES ef_plants(id),
                period TEXT NOT NULL CHECK (length(period) = 7),
                production_tonnes INTEGER NOT NULL
                    CHECK (production_tonnes > 0),
                renewable_energy_mwh INTEGER NOT NULL
                    CHECK (renewable_energy_mwh >= 0),
                grid_energy_mwh INTEGER NOT NULL
                    CHECK (grid_energy_mwh >= 0),
                hydrogen_tonnes INTEGER NOT NULL
                    CHECK (hydrogen_tonnes >= 0),
                co2_captured_tonnes INTEGER NOT NULL
                    CHECK (co2_captured_tonnes >= 0),
                co2_emitted_tonnes INTEGER NOT NULL
                    CHECK (co2_emitted_tonnes >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                verified_by TEXT,
                verified_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (renewable_energy_mwh + grid_energy_mwh > 0),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified') = (verified_by IS NOT NULL))
            )
            """,
            "CREATE UNIQUE INDEX ef_intensity_period_idx"
            " ON ef_intensity_records(plant_id, period)"
            " WHERE status != 'void'",
            "CREATE INDEX ef_intensity_plant_idx"
            " ON ef_intensity_records(plant_id, status, period)",
        ),
    ),
)
