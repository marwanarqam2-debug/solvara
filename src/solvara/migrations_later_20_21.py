"""Schema migrations (versions 20-21).

Split verbatim from ``migrations_later`` so each module stays
small; the aggregator concatenates in version order and
the registry sequence is unchanged.
"""

from __future__ import annotations

LATER_20_21_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        20,
        (
            """
            CREATE TABLE contractors (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('oem','epc','om_provider','specialist','general')),
                contact_email TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL
                    CHECK (status IN ('active','suspended','terminated')),
                day_rate_cents INTEGER NOT NULL DEFAULT 0
                    CHECK (day_rate_cents >= 0),
                hourly_rate_cents INTEGER NOT NULL DEFAULT 0
                    CHECK (hourly_rate_cents >= 0),
                insurance_expiry_on TEXT,
                rating_bp INTEGER CHECK (rating_bp IS NULL
                    OR (rating_bp >= 0 AND rating_bp <= 10000)),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX contractors_status_idx ON contractors(status, kind)",
            """
            CREATE TABLE work_assignments (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                work_order_id INTEGER NOT NULL REFERENCES work_orders(id),
                contractor_id INTEGER NOT NULL REFERENCES contractors(id),
                role TEXT NOT NULL CHECK (role IN
                    ('lead','support','specialist','supervisor')),
                starts_on TEXT NOT NULL,
                ends_on TEXT,
                status TEXT NOT NULL
                    CHECK (status IN ('active','completed','cancelled')),
                assigned_by TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on IS NULL OR ends_on > starts_on)
            )
            """,
            "CREATE INDEX assignments_contractor_idx" " ON work_assignments(contractor_id, status)",
            "CREATE INDEX assignments_work_idx" " ON work_assignments(work_order_id, status)",
            """
            CREATE TABLE cost_entries (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                work_order_id INTEGER NOT NULL REFERENCES work_orders(id),
                contractor_id INTEGER REFERENCES contractors(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('labour','parts','equipment','travel','other')),
                description TEXT NOT NULL,
                quantity_milli INTEGER NOT NULL CHECK (quantity_milli > 0),
                unit_rate_cents INTEGER NOT NULL CHECK (unit_rate_cents >= 0),
                amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('estimated','actual','approved','void')),
                incurred_on TEXT NOT NULL,
                created_by TEXT NOT NULL,
                approved_by TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX cost_work_idx ON cost_entries(work_order_id, status)",
            "CREATE INDEX cost_contractor_idx" " ON cost_entries(contractor_id, status)",
            "CREATE INDEX cost_incurred_idx ON cost_entries(incurred_on, status)",
            """
            CREATE TABLE budgets (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER REFERENCES sites(id),
                year INTEGER NOT NULL CHECK (year >= 2000 AND year <= 2100),
                created_by TEXT NOT NULL,
                approved_by TEXT NOT NULL DEFAULT '',
                amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0),
                status TEXT NOT NULL
                    CHECK (status IN ('draft','approved','locked')),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX budgets_year_idx ON budgets(year, site_id, status)",
            """
            CREATE TABLE budget_allocations (
                id INTEGER PRIMARY KEY,
                budget_id INTEGER NOT NULL REFERENCES budgets(id),
                category TEXT NOT NULL CHECK (category IN
                    ('labour','parts','contractors','insurance','land','other')),
                month INTEGER NOT NULL CHECK (month >= 1 AND month <= 12),
                amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (budget_id, category, month)
            )
            """,
            "CREATE INDEX allocations_budget_idx"
            " ON budget_allocations(budget_id, category, month)",
        ),
    ),
    (
        21,
        (
            """
            CREATE TABLE asset_links (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                parent_asset_id INTEGER NOT NULL REFERENCES assets(id),
                child_asset_id INTEGER NOT NULL REFERENCES assets(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('string_of','inverter_of','combiner_of',
                     'transformer_of','aux_of')),
                valid_from TEXT NOT NULL,
                valid_to TEXT,
                status TEXT NOT NULL CHECK (status IN ('active','ended')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (parent_asset_id != child_asset_id),
                CHECK (valid_to IS NULL OR valid_to > valid_from)
            )
            """,
            "CREATE INDEX asset_links_child_idx" " ON asset_links(child_asset_id, kind, status)",
            "CREATE INDEX asset_links_parent_idx" " ON asset_links(parent_asset_id, status)",
            """
            CREATE TABLE availability_guarantees (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                contractor_id INTEGER NOT NULL REFERENCES contractors(id),
                period_start TEXT NOT NULL,
                period_end TEXT NOT NULL,
                guaranteed_bp INTEGER NOT NULL
                    CHECK (guaranteed_bp >= 0 AND guaranteed_bp <= 10000),
                ld_rate_cents_per_bp INTEGER NOT NULL
                    CHECK (ld_rate_cents_per_bp >= 0),
                ld_cap_cents INTEGER
                    CHECK (ld_cap_cents IS NULL OR ld_cap_cents > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','settled','void')),
                measured_bp INTEGER CHECK (measured_bp IS NULL
                    OR (measured_bp >= 0 AND measured_bp <= 10000)),
                shortfall_bp INTEGER CHECK (shortfall_bp IS NULL
                    OR (shortfall_bp >= 0 AND shortfall_bp <= 10000)),
                ld_cents INTEGER
                    CHECK (ld_cents IS NULL OR ld_cents >= 0),
                created_by TEXT NOT NULL,
                measured_by TEXT NOT NULL DEFAULT '',
                measured_on TEXT,
                settled_by TEXT NOT NULL DEFAULT '',
                settled_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (period_end > period_start)
            )
            """,
            "CREATE INDEX guarantees_site_idx" " ON availability_guarantees(site_id, status)",
            "CREATE INDEX guarantees_contractor_idx"
            " ON availability_guarantees(contractor_id, status)",
        ),
    ),
)
