"""Schema migrations (versions 30-33).

Round 96 split this >500-line module: versions 30-31 stay
here, versions 32-33 moved verbatim to smaller range modules,
and this module concatenates them in the original version
order under the existing name, so the registry schema.py
builds is byte-for-byte the same sequence of statements.
"""

from __future__ import annotations

from solvara.migrations_recent_32_33 import RECENT_32_33_MIGRATIONS

_RECENT_30_31_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        30,
        (
            """
            CREATE TABLE electrolysers (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                technology TEXT NOT NULL CHECK (technology IN
                    ('pem','alkaline','soec')),
                rated_capacity_kw INTEGER NOT NULL
                    CHECK (rated_capacity_kw > 0),
                stack_count INTEGER NOT NULL CHECK (stack_count > 0),
                efficiency_bp INTEGER NOT NULL
                    CHECK (efficiency_bp BETWEEN 3000 AND 9500),
                status TEXT NOT NULL CHECK (status IN
                    ('commissioning','operational','maintenance',
                     'decommissioned')),
                commissioned_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX electrolysers_site_idx" " ON electrolysers(site_id, status)",
            """
            CREATE TABLE hydrogen_production (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                electrolyser_id INTEGER NOT NULL
                    REFERENCES electrolysers(id),
                period_on TEXT NOT NULL,
                operating_hours_milli INTEGER NOT NULL
                    CHECK (operating_hours_milli BETWEEN 1 AND 24000),
                electricity_kwh INTEGER NOT NULL
                    CHECK (electricity_kwh > 0),
                hydrogen_kg_milli INTEGER NOT NULL
                    CHECK (hydrogen_kg_milli > 0),
                water_litres INTEGER NOT NULL CHECK (water_litres > 0),
                specific_milli_kwh_per_kg INTEGER NOT NULL
                    CHECK (specific_milli_kwh_per_kg > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','locked')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (electrolyser_id, period_on),
                CHECK ((status = 'draft') = (confirmed_by IS NULL)),
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL))
            )
            """,
            "CREATE INDEX hydrogen_production_electrolyser_idx"
            " ON hydrogen_production(electrolyser_id, period_on, status)",
            """
            CREATE TABLE hydrogen_storage (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                storage_type TEXT NOT NULL CHECK (storage_type IN
                    ('compressed','liquid','metal_hydride')),
                capacity_kg_milli INTEGER NOT NULL
                    CHECK (capacity_kg_milli > 0),
                inventory_kg_milli INTEGER NOT NULL DEFAULT 0
                    CHECK (inventory_kg_milli >= 0
                        AND inventory_kg_milli <= capacity_kg_milli),
                pressure_bar_milli INTEGER NOT NULL
                    CHECK (pressure_bar_milli > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('in_service','inspection','out_of_service')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX hydrogen_storage_site_idx" " ON hydrogen_storage(site_id, status)",
            """
            CREATE TABLE storage_movements (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                storage_id INTEGER NOT NULL REFERENCES hydrogen_storage(id),
                direction TEXT NOT NULL CHECK (direction IN ('in','out')),
                quantity_kg_milli INTEGER NOT NULL
                    CHECK (quantity_kg_milli > 0),
                reference TEXT NOT NULL DEFAULT '',
                movement_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','cancelled')),
                recorded_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                cancelled_by TEXT,
                cancelled_on TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((cancelled_by IS NULL) = (cancelled_on IS NULL)),
                CHECK ((status = 'cancelled') = (cancelled_by IS NOT NULL))
            )
            """,
            "CREATE INDEX storage_movements_storage_idx"
            " ON storage_movements(storage_id, movement_on, status)",
            """
            CREATE TABLE offtake_contracts (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                counterparty TEXT NOT NULL,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                contracted_kg_milli INTEGER NOT NULL
                    CHECK (contracted_kg_milli > 0),
                price_micro_cents_per_kg INTEGER NOT NULL
                    CHECK (price_micro_cents_per_kg > 0),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                take_or_pay_bp INTEGER NOT NULL
                    CHECK (take_or_pay_bp BETWEEN 0 AND 10000),
                created_by TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','expired','terminated')),
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on)
            )
            """,
            "CREATE INDEX offtake_contracts_site_idx"
            " ON offtake_contracts(site_id, status, starts_on)",
            """
            CREATE TABLE offtake_deliveries (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                contract_id INTEGER NOT NULL REFERENCES offtake_contracts(id),
                storage_id INTEGER NOT NULL REFERENCES hydrogen_storage(id),
                delivery_on TEXT NOT NULL,
                quantity_kg_milli INTEGER NOT NULL
                    CHECK (quantity_kg_milli > 0),
                invoiced_cents INTEGER CHECK (invoiced_cents IS NULL
                    OR invoiced_cents >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('scheduled','delivered','invoiced','cancelled')),
                created_by TEXT NOT NULL,
                delivered_by TEXT,
                invoiced_by TEXT,
                cancelled_by TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (status NOT IN ('delivered','invoiced')
                    OR delivered_by IS NOT NULL),
                CHECK ((status = 'invoiced') = (invoiced_by IS NOT NULL)),
                CHECK ((status = 'invoiced') = (invoiced_cents IS NOT NULL)),
                CHECK ((status = 'cancelled') = (cancelled_by IS NOT NULL))
            )
            """,
            "CREATE INDEX offtake_deliveries_contract_idx"
            " ON offtake_deliveries(contract_id, delivery_on, status)",
            "CREATE INDEX offtake_deliveries_storage_idx"
            " ON offtake_deliveries(storage_id, status)",
            """
            CREATE TABLE quality_tests (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                storage_id INTEGER REFERENCES hydrogen_storage(id),
                production_id INTEGER REFERENCES hydrogen_production(id),
                test_on TEXT NOT NULL,
                purity_bp INTEGER NOT NULL
                    CHECK (purity_bp BETWEEN 0 AND 10000),
                contaminants TEXT NOT NULL DEFAULT '',
                result TEXT NOT NULL CHECK (result IN ('pass','fail')),
                tester TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((storage_id IS NULL) != (production_id IS NULL)),
                CHECK (result = 'fail' OR purity_bp >= 9900)
            )
            """,
            "CREATE INDEX quality_tests_storage_idx"
            " ON quality_tests(storage_id, test_on, result)",
            "CREATE INDEX quality_tests_production_idx"
            " ON quality_tests(production_id, test_on, result)",
        ),
    ),
    (
        31,
        (
            """
            CREATE TABLE ev_chargers (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                connector_type TEXT NOT NULL CHECK (connector_type IN
                    ('ccs','chademo','type2')),
                max_power_w INTEGER NOT NULL CHECK (max_power_w > 0),
                bidirectional INTEGER NOT NULL DEFAULT 0
                    CHECK (bidirectional IN (0, 1)),
                status TEXT NOT NULL CHECK (status IN
                    ('commissioning','available','faulted',
                     'maintenance','decommissioned')),
                installed_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX ev_chargers_site_idx" " ON ev_chargers(site_id, status, connector_type)",
            """
            CREATE TABLE ev_vehicles (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                fleet_name TEXT NOT NULL,
                battery_capacity_wh INTEGER NOT NULL
                    CHECK (battery_capacity_wh > 0),
                max_charge_w INTEGER NOT NULL CHECK (max_charge_w > 0),
                max_discharge_w INTEGER NOT NULL
                    CHECK (max_discharge_w >= 0),
                v2g_capable INTEGER NOT NULL DEFAULT 0
                    CHECK (v2g_capable IN (0, 1)),
                status TEXT NOT NULL CHECK (status IN
                    ('active','maintenance','retired')),
                odometer_milli_km INTEGER NOT NULL DEFAULT 0
                    CHECK (odometer_milli_km >= 0),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((v2g_capable = 1) = (max_discharge_w > 0))
            )
            """,
            "CREATE INDEX ev_vehicles_fleet_idx" " ON ev_vehicles(fleet_name, status)",
            """
            CREATE TABLE charging_sessions (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                charger_id INTEGER NOT NULL REFERENCES ev_chargers(id),
                vehicle_id INTEGER NOT NULL REFERENCES ev_vehicles(id),
                starts_at TEXT NOT NULL,
                ends_at TEXT,
                energy_delivered_wh INTEGER NOT NULL DEFAULT 0
                    CHECK (energy_delivered_wh >= 0),
                energy_exported_wh INTEGER NOT NULL DEFAULT 0
                    CHECK (energy_exported_wh >= 0),
                tariff_id INTEGER REFERENCES tariffs(id),
                tariff_reference TEXT NOT NULL DEFAULT '',
                price_micro_cents_per_kwh INTEGER NOT NULL
                    CHECK (price_micro_cents_per_kwh >= 0),
                export_price_micro_cents_per_kwh INTEGER NOT NULL
                    CHECK (export_price_micro_cents_per_kwh >= 0),
                cost_milli_cents INTEGER NOT NULL DEFAULT 0,
                soc_start_bp INTEGER NOT NULL
                    CHECK (soc_start_bp BETWEEN 0 AND 10000),
                soc_end_bp INTEGER
                    CHECK (soc_end_bp IS NULL
                        OR soc_end_bp BETWEEN 0 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('active','completed','interrupted','cancelled')),
                created_by TEXT NOT NULL,
                closed_by TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_at IS NULL OR ends_at > starts_at),
                CHECK ((status = 'active') = (ends_at IS NULL)),
                CHECK ((status IN ('completed','interrupted'))
                    = (soc_end_bp IS NOT NULL)),
                CHECK ((status = 'active') = (closed_by IS NULL)),
                CHECK (status != 'cancelled'
                    OR (energy_delivered_wh = 0
                        AND energy_exported_wh = 0
                        AND cost_milli_cents = 0)),
                CHECK (status != 'completed'
                    OR energy_delivered_wh + energy_exported_wh > 0)
            )
            """,
            "CREATE INDEX charging_sessions_charger_idx"
            " ON charging_sessions(charger_id, starts_at, status)",
            "CREATE INDEX charging_sessions_vehicle_idx"
            " ON charging_sessions(vehicle_id, starts_at, status)",
            """
            CREATE TABLE v2g_dispatches (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                vehicle_id INTEGER NOT NULL REFERENCES ev_vehicles(id),
                charger_id INTEGER NOT NULL REFERENCES ev_chargers(id),
                starts_at TEXT NOT NULL,
                ends_at TEXT NOT NULL,
                committed_w INTEGER NOT NULL CHECK (committed_w > 0),
                delivered_wh INTEGER NOT NULL DEFAULT 0
                    CHECK (delivered_wh >= 0),
                price_micro_cents_per_kwh INTEGER NOT NULL
                    CHECK (price_micro_cents_per_kwh >= 0),
                revenue_milli_cents INTEGER NOT NULL DEFAULT 0
                    CHECK (revenue_milli_cents >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('scheduled','dispatched','completed','failed',
                     'cancelled')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_at TEXT,
                closed_by TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_at > starts_at),
                CHECK ((approved_by IS NULL) = (approved_at IS NULL)),
                CHECK (status NOT IN ('dispatched','completed','failed')
                    OR approved_by IS NOT NULL),
                CHECK ((status IN ('completed','failed','cancelled'))
                    = (closed_by IS NOT NULL)),
                CHECK (status = 'completed' OR delivered_wh = 0),
                CHECK (status = 'completed' OR revenue_milli_cents = 0)
            )
            """,
            "CREATE INDEX v2g_dispatches_vehicle_idx"
            " ON v2g_dispatches(vehicle_id, starts_at, status)",
            "CREATE INDEX v2g_dispatches_charger_idx"
            " ON v2g_dispatches(charger_id, starts_at, status)",
            """
            CREATE TABLE charger_faults (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                charger_id INTEGER NOT NULL REFERENCES ev_chargers(id),
                reported_on TEXT NOT NULL,
                severity TEXT NOT NULL CHECK (severity IN
                    ('minor','major','critical')),
                description TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('open','in_repair','resolved')),
                resolved_on TEXT,
                created_by TEXT NOT NULL,
                resolved_by TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (resolved_on IS NULL
                    OR resolved_on >= reported_on),
                CHECK ((status = 'resolved')
                    = (resolved_on IS NOT NULL)),
                CHECK ((resolved_on IS NULL)
                    = (resolved_by IS NULL))
            )
            """,
            "CREATE INDEX charger_faults_charger_idx"
            " ON charger_faults(charger_id, status, severity, reported_on)",
            """
            CREATE TABLE depot_energy (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                period_on TEXT NOT NULL,
                solar_self_consumed_wh INTEGER NOT NULL
                    CHECK (solar_self_consumed_wh >= 0),
                grid_import_wh INTEGER NOT NULL
                    CHECK (grid_import_wh >= 0),
                grid_export_wh INTEGER NOT NULL
                    CHECK (grid_export_wh >= 0),
                fleet_consumption_wh INTEGER NOT NULL
                    CHECK (fleet_consumption_wh >= 0),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','locked')),
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (site_id, period_on),
                CHECK ((status = 'draft') = (confirmed_by IS NULL)),
                CHECK ((confirmed_by IS NULL)
                    = (confirmed_on IS NULL)),
                CHECK (fleet_consumption_wh
                    <= solar_self_consumed_wh + grid_import_wh)
            )
            """,
            "CREATE INDEX depot_energy_site_idx" " ON depot_energy(site_id, period_on, status)",
        ),
    ),
)

RECENT_30_33_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    _RECENT_30_31_MIGRATIONS + RECENT_32_33_MIGRATIONS
)
