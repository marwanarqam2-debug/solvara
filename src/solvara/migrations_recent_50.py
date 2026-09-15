"""Schema migrations (versions 50-50).

Split verbatim from ``migrations_recent_49_50`` so each module stays
small; the aggregator concatenates in version order and
the registry sequence is unchanged.
"""

from __future__ import annotations

RECENT_50_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        50,
        (
            """
            CREATE TABLE retrofit_installations (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                package_id INTEGER NOT NULL
                    REFERENCES retrofit_packages(id),
                contractor_id INTEGER NOT NULL REFERENCES contractors(id),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','in_progress','completed','verified',
                     'cancelled')),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                measures_completed INTEGER NOT NULL DEFAULT 0
                    CHECK (measures_completed >= 0),
                actual_cost_cents INTEGER
                    CHECK (actual_cost_cents IS NULL
                        OR actual_cost_cents >= 0),
                completed_on TEXT,
                verified_by TEXT,
                verified_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on >= starts_on),
                CHECK ((status IN ('completed','verified'))
                    = (completed_on IS NOT NULL)),
                CHECK (status NOT IN ('completed','verified')
                    OR actual_cost_cents IS NOT NULL),
                CHECK (completed_on IS NULL OR completed_on >= starts_on),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified') = (verified_by IS NOT NULL)),
                CHECK (verified_on IS NULL OR verified_on >= completed_on)
            )
            """,
            "CREATE INDEX retrofit_installations_package_idx"
            " ON retrofit_installations(package_id, status)",
            "CREATE INDEX retrofit_installations_contractor_idx"
            " ON retrofit_installations(contractor_id, status)",
            """
            CREATE TABLE retrofit_mv_records (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                building_id INTEGER NOT NULL
                    REFERENCES retrofit_buildings(id),
                package_id INTEGER REFERENCES retrofit_packages(id),
                method TEXT NOT NULL CHECK (method IN
                    ('ipmvp_option_a','ipmvp_option_b','ipmvp_option_c',
                     'ipmvp_option_d','deemed','metered')),
                period_start TEXT NOT NULL,
                period_end TEXT NOT NULL,
                baseline_wh INTEGER NOT NULL CHECK (baseline_wh > 0),
                actual_wh INTEGER NOT NULL CHECK (actual_wh >= 0),
                adjustment_wh INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL CHECK (status IN
                    ('recorded','verified','void')),
                verified_by TEXT,
                verified_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (period_end > period_start),
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified') = (verified_by IS NOT NULL)),
                CHECK (verified_on IS NULL OR verified_on >= period_end)
            )
            """,
            "CREATE INDEX retrofit_mv_building_idx"
            " ON retrofit_mv_records(building_id, status, period_start)",
            "CREATE INDEX retrofit_mv_package_idx" " ON retrofit_mv_records(package_id, status)",
            """
            CREATE TABLE retrofit_incentives (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                building_id INTEGER NOT NULL
                    REFERENCES retrofit_buildings(id),
                package_id INTEGER REFERENCES retrofit_packages(id),
                programme TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN
                    ('grant','rebate','tax_credit','loan','subsidy')),
                applied_cents INTEGER NOT NULL CHECK (applied_cents > 0),
                approved_cents INTEGER
                    CHECK (approved_cents IS NULL OR approved_cents >= 0),
                paid_cents INTEGER
                    CHECK (paid_cents IS NULL OR paid_cents >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('applied','approved','paid','rejected','expired')),
                applied_on TEXT NOT NULL,
                decided_by TEXT,
                decided_on TEXT,
                paid_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (approved_cents IS NULL
                    OR approved_cents <= applied_cents),
                CHECK (paid_cents IS NULL OR approved_cents IS NOT NULL),
                CHECK (paid_cents IS NULL OR paid_cents <= approved_cents),
                CHECK ((decided_by IS NULL) = (decided_on IS NULL)),
                CHECK (status NOT IN ('approved','paid','rejected')
                    OR decided_by IS NOT NULL),
                CHECK (status NOT IN ('approved','paid')
                    OR approved_cents IS NOT NULL),
                CHECK (status != 'paid' OR paid_on IS NOT NULL),
                CHECK (status != 'paid' OR paid_cents IS NOT NULL),
                CHECK (decided_on IS NULL OR decided_on >= applied_on),
                CHECK (paid_on IS NULL OR paid_on >= decided_on)
            )
            """,
            "CREATE INDEX retrofit_incentives_building_idx"
            " ON retrofit_incentives(building_id, status)",
            """
            CREATE TABLE retrofit_epc_contracts (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                building_id INTEGER NOT NULL
                    REFERENCES retrofit_buildings(id),
                contractor_id INTEGER NOT NULL REFERENCES contractors(id),
                guaranteed_annual_saving_wh INTEGER NOT NULL
                    CHECK (guaranteed_annual_saving_wh > 0),
                annual_fee_cents INTEGER NOT NULL
                    CHECK (annual_fee_cents >= 0),
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','expired','terminated')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on)
            )
            """,
            "CREATE INDEX retrofit_epc_building_idx"
            " ON retrofit_epc_contracts(building_id, status)",
            "CREATE INDEX retrofit_epc_contractor_idx"
            " ON retrofit_epc_contracts(contractor_id, status)",
            """
            CREATE TABLE retrofit_complaints (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                building_id INTEGER NOT NULL
                    REFERENCES retrofit_buildings(id),
                category TEXT NOT NULL CHECK (category IN
                    ('too_hot','too_cold','draught','humidity','noise',
                     'air_quality','other')),
                severity TEXT NOT NULL CHECK (severity IN
                    ('low','medium','high','critical')),
                reported_on TEXT NOT NULL,
                description TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('open','investigating','resolved','closed')),
                resolved_by TEXT,
                resolved_on TEXT,
                resolution TEXT NOT NULL DEFAULT '',
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((resolved_by IS NULL) = (resolved_on IS NULL)),
                CHECK ((status IN ('resolved','closed'))
                    = (resolved_by IS NOT NULL)),
                CHECK (resolved_on IS NULL OR resolved_on >= reported_on)
            )
            """,
            "CREATE INDEX retrofit_complaints_building_idx"
            " ON retrofit_complaints(building_id, status, severity)",
        ),
    ),
)
