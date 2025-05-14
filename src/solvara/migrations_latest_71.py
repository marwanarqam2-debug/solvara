"""Schema migration (version 71): V2G aggregator settlement.

Registers aggregator pools that bid many vehicles as one market
participant, the enrolled member vehicles with their export limits
and state-of-charge floors, the settlement periods where market
revenue, availability payments and imbalance penalties land, and
the per-member allocations that split a settlement's net
distributable amount. This is the money layer above per-vehicle
V2G dispatch (``ev_v2g``), which commits and delivers energy for
one vehicle at a time and never pools revenue across a fleet.
"""

from __future__ import annotations

LATEST_71_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        71,
        (
            """
            CREATE TABLE v2gagg_pools (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                market TEXT NOT NULL CHECK (market IN
                    ('balancing','capacity','frequency_response',
                     'wholesale_arbitrage','local_flexibility')),
                operator_name TEXT NOT NULL,
                fee_bp INTEGER NOT NULL CHECK (fee_bp BETWEEN 0 AND 5000),
                degradation_micro_cents_per_kwh INTEGER NOT NULL
                    CHECK (degradation_micro_cents_per_kwh >= 0),
                min_members INTEGER NOT NULL CHECK (min_members > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','closed')),
                opened_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX v2gagg_pools_idx ON v2gagg_pools(site_id, status)",
            """
            CREATE TABLE v2gagg_members (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                pool_id INTEGER NOT NULL REFERENCES v2gagg_pools(id),
                vehicle_id INTEGER NOT NULL REFERENCES ev_vehicles(id),
                enrolled_on TEXT NOT NULL,
                export_limit_w INTEGER NOT NULL CHECK (export_limit_w > 0),
                soc_floor_bp INTEGER NOT NULL
                    CHECK (soc_floor_bp BETWEEN 0 AND 9000),
                availability_target_bp INTEGER NOT NULL
                    CHECK (availability_target_bp BETWEEN 0 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('enrolled','active','suspended','withdrawn')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (pool_id, vehicle_id),
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK (status NOT IN ('active','suspended')
                       OR confirmed_by IS NOT NULL),
                CHECK (status <> 'enrolled' OR confirmed_by IS NULL),
                CHECK (confirmed_on IS NULL
                       OR confirmed_on >= enrolled_on)
            )
            """,
            "CREATE INDEX v2gagg_members_idx"
            " ON v2gagg_members(pool_id, status)",
            """
            CREATE TABLE v2gagg_settlements (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                pool_id INTEGER NOT NULL REFERENCES v2gagg_pools(id),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                exported_wh INTEGER NOT NULL CHECK (exported_wh >= 0),
                imported_wh INTEGER NOT NULL CHECK (imported_wh >= 0),
                energy_revenue_cents INTEGER NOT NULL
                    CHECK (energy_revenue_cents >= 0),
                availability_cents INTEGER NOT NULL
                    CHECK (availability_cents >= 0),
                imbalance_penalty_cents INTEGER NOT NULL
                    CHECK (imbalance_penalty_cents >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','confirmed','paid','void')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on),
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK (status NOT IN ('confirmed','paid')
                       OR confirmed_by IS NOT NULL),
                CHECK (status <> 'draft' OR confirmed_by IS NULL),
                CHECK (confirmed_on IS NULL OR confirmed_on >= ends_on)
            )
            """,
            "CREATE INDEX v2gagg_settlements_idx"
            " ON v2gagg_settlements(pool_id, status, starts_on)",
            """
            CREATE TABLE v2gagg_allocations (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                settlement_id INTEGER NOT NULL
                    REFERENCES v2gagg_settlements(id),
                member_id INTEGER NOT NULL REFERENCES v2gagg_members(id),
                exported_wh INTEGER NOT NULL CHECK (exported_wh >= 0),
                availability_minutes INTEGER NOT NULL
                    CHECK (availability_minutes >= 0),
                gross_share_cents INTEGER NOT NULL
                    CHECK (gross_share_cents >= 0),
                degradation_cents INTEGER NOT NULL
                    CHECK (degradation_cents >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('pending','approved','paid','held','void')),
                created_by TEXT NOT NULL,
                confirmed_by TEXT,
                confirmed_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (settlement_id, member_id),
                CHECK (degradation_cents <= gross_share_cents),
                CHECK ((confirmed_by IS NULL) = (confirmed_on IS NULL)),
                CHECK (status NOT IN ('approved','paid')
                       OR confirmed_by IS NOT NULL),
                CHECK (status NOT IN ('pending','held')
                       OR confirmed_by IS NULL)
            )
            """,
            "CREATE INDEX v2gagg_allocations_idx"
            " ON v2gagg_allocations(settlement_id, status)",
        ),
    ),
)
