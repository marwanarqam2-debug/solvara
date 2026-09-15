"""Schema migrations (versions 30-33).

Round 96 split this >500-line module: versions 30-31 stay
here, versions 32-33 moved verbatim to smaller range modules,
and this module concatenates them in the original version
order under the existing name, so the registry schema.py
builds is byte-for-byte the same sequence of statements.
"""

from __future__ import annotations

from solvara.migrations_recent_31 import RECENT_31_MIGRATIONS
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
)

RECENT_30_33_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    _RECENT_30_31_MIGRATIONS + RECENT_31_MIGRATIONS + RECENT_32_33_MIGRATIONS
)
