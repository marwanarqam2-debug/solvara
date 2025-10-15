"""Schema migrations (version 52), split from ``migrations_latest_51_52``.

Append-only and verbatim: round 96 moved these versions out of
the >500-line ``migrations_latest_51_52`` module without editing a statement;
``migrations_latest_51_52`` concatenates them back in version order.
"""

from __future__ import annotations

LATEST_52_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        52,
        (
            """
            CREATE TABLE sl_packs (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                source TEXT NOT NULL CHECK (source IN
                    ('ev_fleet','stationary_storage','warranty_return',
                     'decommissioned_asset')),
                chemistry TEXT NOT NULL CHECK (chemistry IN
                    ('lfp','nmc','nca','lmo','lead_acid')),
                manufacturer TEXT NOT NULL,
                original_capacity_wh INTEGER NOT NULL
                    CHECK (original_capacity_wh > 0),
                module_count INTEGER NOT NULL CHECK (module_count > 0),
                received_on TEXT NOT NULL,
                acquisition_cost_cents INTEGER NOT NULL
                    CHECK (acquisition_cost_cents >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('received','quarantine','testing','graded',
                     'repurposing','repurposed','rejected','recycled')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX sl_packs_idx" " ON sl_packs(site_id, status, received_on)",
            """
            CREATE TABLE sl_grades (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                pack_id INTEGER NOT NULL REFERENCES sl_packs(id),
                assessed_on TEXT NOT NULL,
                measured_capacity_wh INTEGER NOT NULL
                    CHECK (measured_capacity_wh >= 0),
                soh_bp INTEGER NOT NULL CHECK (soh_bp BETWEEN 0 AND 10000),
                grade TEXT NOT NULL CHECK (grade IN ('A','B','C','D','reject')),
                resistance_milliohm INTEGER NOT NULL
                    CHECK (resistance_milliohm > 0),
                cycle_count INTEGER NOT NULL CHECK (cycle_count >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified') = (verified_by IS NOT NULL)),
                CHECK (verified_on IS NULL OR verified_on >= assessed_on)
            )
            """,
            "CREATE INDEX sl_grades_idx" " ON sl_grades(pack_id, status, assessed_on)",
            """
            CREATE TABLE sl_modules (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                pack_id INTEGER NOT NULL REFERENCES sl_packs(id),
                position INTEGER NOT NULL CHECK (position > 0),
                nominal_wh INTEGER NOT NULL CHECK (nominal_wh > 0),
                usable_wh INTEGER NOT NULL DEFAULT 0
                    CHECK (usable_wh >= 0 AND usable_wh <= nominal_wh),
                status TEXT NOT NULL CHECK (status IN
                    ('harvested','testing','passed','failed','allocated',
                     'installed','recycled')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (pack_id, position)
            )
            """,
            "CREATE INDEX sl_modules_idx" " ON sl_modules(pack_id, status)",
            """
            CREATE TABLE sl_module_tests (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                module_id INTEGER NOT NULL REFERENCES sl_modules(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('capacity','impedance','insulation','self_discharge')),
                tested_on TEXT NOT NULL,
                measured_milli INTEGER NOT NULL CHECK (measured_milli >= 0),
                limit_milli INTEGER NOT NULL CHECK (limit_milli > 0),
                result TEXT NOT NULL CHECK (result IN ('pass','fail')),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','verified','void')),
                created_by TEXT NOT NULL,
                verified_by TEXT,
                verified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((verified_by IS NULL) = (verified_on IS NULL)),
                CHECK ((status = 'verified') = (verified_by IS NOT NULL)),
                CHECK (verified_on IS NULL OR verified_on >= tested_on)
            )
            """,
            "CREATE INDEX sl_module_tests_idx"
            " ON sl_module_tests(module_id, kind, status, tested_on)",
            """
            CREATE TABLE sl_lines (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                site_id INTEGER NOT NULL REFERENCES sites(id),
                name TEXT NOT NULL,
                process TEXT NOT NULL CHECK (process IN
                    ('disassembly','testing','reassembly','full')),
                daily_capacity_modules INTEGER NOT NULL
                    CHECK (daily_capacity_modules > 0),
                min_grade TEXT NOT NULL CHECK (min_grade IN ('A','B','C','D')),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','maintenance','retired')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX sl_lines_idx" " ON sl_lines(site_id, status)",
            """
            CREATE TABLE sl_batches (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                line_id INTEGER NOT NULL REFERENCES sl_lines(id),
                name TEXT NOT NULL,
                application TEXT NOT NULL CHECK (application IN
                    ('stationary_storage','backup_power','microgrid',
                     'ev_charging_buffer','telecom')),
                target_capacity_wh INTEGER NOT NULL
                    CHECK (target_capacity_wh > 0),
                min_soh_bp INTEGER NOT NULL
                    CHECK (min_soh_bp BETWEEN 1 AND 10000),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','in_progress','completed','certified',
                     'cancelled')),
                created_by TEXT NOT NULL,
                certified_by TEXT,
                certified_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((certified_by IS NULL) = (certified_on IS NULL)),
                CHECK ((status = 'certified') = (certified_by IS NOT NULL))
            )
            """,
            "CREATE INDEX sl_batches_idx" " ON sl_batches(line_id, status)",
            """
            CREATE TABLE sl_batch_modules (
                id INTEGER PRIMARY KEY,
                batch_id INTEGER NOT NULL REFERENCES sl_batches(id),
                module_id INTEGER NOT NULL UNIQUE REFERENCES sl_modules(id),
                allocated_on TEXT NOT NULL,
                created_by TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (batch_id, module_id)
            )
            """,
            "CREATE INDEX sl_batch_modules_idx" " ON sl_batch_modules(batch_id)",
            """
            CREATE TABLE sl_deployments (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                batch_id INTEGER NOT NULL REFERENCES sl_batches(id),
                site_id INTEGER NOT NULL REFERENCES sites(id),
                customer TEXT NOT NULL,
                installed_on TEXT,
                contracted_capacity_wh INTEGER NOT NULL
                    CHECK (contracted_capacity_wh > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('planned','active','suspended','decommissioned',
                     'returned')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (status = 'planned' OR installed_on IS NOT NULL)
            )
            """,
            "CREATE INDEX sl_deployments_idx" " ON sl_deployments(batch_id, status)",
            """
            CREATE TABLE sl_contracts (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                deployment_id INTEGER NOT NULL REFERENCES sl_deployments(id),
                kind TEXT NOT NULL CHECK (kind IN ('sale','lease')),
                counterparty TEXT NOT NULL,
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                price_cents INTEGER NOT NULL CHECK (price_cents > 0),
                deposit_cents INTEGER NOT NULL CHECK (deposit_cents >= 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','expired','terminated')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on)
            )
            """,
            "CREATE INDEX sl_contracts_idx" " ON sl_contracts(deployment_id, status, starts_on)",
            """
            CREATE TABLE sl_warranties (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                deployment_id INTEGER NOT NULL REFERENCES sl_deployments(id),
                provider TEXT NOT NULL,
                starts_on TEXT NOT NULL,
                ends_on TEXT NOT NULL,
                coverage_bp INTEGER NOT NULL
                    CHECK (coverage_bp BETWEEN 1 AND 10000),
                capacity_floor_bp INTEGER NOT NULL
                    CHECK (capacity_floor_bp BETWEEN 1 AND 10000),
                claim_limit_cents INTEGER NOT NULL
                    CHECK (claim_limit_cents > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('draft','active','suspended','expired','terminated')),
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK (ends_on > starts_on)
            )
            """,
            "CREATE INDEX sl_warranties_idx" " ON sl_warranties(deployment_id, status, ends_on)",
            """
            CREATE TABLE sl_warranty_claims (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                warranty_id INTEGER NOT NULL REFERENCES sl_warranties(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('capacity_shortfall','defect','safety')),
                claimed_on TEXT NOT NULL,
                measured_soh_bp INTEGER NOT NULL
                    CHECK (measured_soh_bp BETWEEN 0 AND 10000),
                claimed_cents INTEGER NOT NULL CHECK (claimed_cents > 0),
                status TEXT NOT NULL CHECK (status IN
                    ('reported','under_review','approved','rejected',
                     'paid','closed')),
                created_by TEXT NOT NULL,
                decided_by TEXT,
                decided_on TEXT,
                paid_on TEXT,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((decided_by IS NULL) = (decided_on IS NULL)),
                CHECK (decided_on IS NULL OR decided_on >= claimed_on),
                CHECK (status != 'paid' OR paid_on IS NOT NULL),
                CHECK (paid_on IS NULL OR paid_on >= claimed_on)
            )
            """,
            "CREATE INDEX sl_warranty_claims_idx"
            " ON sl_warranty_claims(warranty_id, status, claimed_on)",
            """
            CREATE TABLE sl_incidents (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                pack_id INTEGER REFERENCES sl_packs(id),
                deployment_id INTEGER REFERENCES sl_deployments(id),
                kind TEXT NOT NULL CHECK (kind IN
                    ('thermal','swelling','leak','short_circuit','fire',
                     'mechanical')),
                severity TEXT NOT NULL CHECK (severity IN
                    ('minor','major','critical')),
                detected_on TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN
                    ('reported','investigating','contained','resolved',
                     'closed')),
                contained_on TEXT,
                closed_by TEXT,
                closed_on TEXT,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK ((pack_id IS NULL) != (deployment_id IS NULL)),
                CHECK (contained_on IS NULL OR contained_on >= detected_on),
                CHECK ((closed_by IS NULL) = (closed_on IS NULL)),
                CHECK ((status = 'closed') = (closed_by IS NOT NULL)),
                CHECK (closed_on IS NULL OR closed_on >= detected_on)
            )
            """,
            "CREATE INDEX sl_incidents_idx" " ON sl_incidents(status, severity, detected_on)",
            """
            CREATE TABLE sl_dispositions (
                id INTEGER PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                pack_id INTEGER NOT NULL REFERENCES sl_packs(id),
                method TEXT NOT NULL CHECK (method IN
                    ('recycling','energy_recovery','hazardous_disposal')),
                occurred_on TEXT NOT NULL,
                mass_grams INTEGER NOT NULL CHECK (mass_grams > 0),
                recovered_bp INTEGER NOT NULL
                    CHECK (recovered_bp BETWEEN 0 AND 10000),
                proceeds_cents INTEGER NOT NULL CHECK (proceeds_cents >= 0),
                cost_cents INTEGER NOT NULL CHECK (cost_cents >= 0),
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
            "CREATE INDEX sl_dispositions_idx" " ON sl_dispositions(pack_id, status, occurred_on)",
            "CREATE UNIQUE INDEX sl_deployments_live_idx"
            " ON sl_deployments(batch_id)"
            " WHERE status IN ('planned','active','suspended')",
        ),
    ),
)
